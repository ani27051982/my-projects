# Author: Animesh Kumar Dubey
"""Simulated payout partners behind the same interface a real one would offer.

Each partner has its own path. Messages are ISO 20022 XML over mutual TLS with a detached signature:

- POST /{partner}/payments            a pacs.008 credit transfer, answered with a pacs.002 report
- GET  /{partner}/payments/{id}       what happened to it; 404 when it never arrived
- POST /{partner}/payments/{id}/cancel  refuse it from now on, unless it was already handled
- GET  /{partner}/quotes              the exchange rate the partner offers now

Test accounts are listed in ledger.py. /health, /ledger and /fx/mid.xml exist for the local platform
only; a real partner has nothing like them.
"""

from __future__ import annotations

import asyncio
import os
import random
import ssl
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

import uvicorn
from defusedxml import ElementTree
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse

from app import fx
from app.jws import SignatureCheck
from app.ledger import BASE_SUCCESS, Entry, Ledger

NS = "{urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08}"


def known(partner: str) -> str:
    if partner not in BASE_SUCCESS:
        raise HTTPException(404, "no such partner")
    return partner


Partner = Annotated[str, Depends(known)]
Signature = Annotated[str | None, Header(alias="X-JWS-Signature")]


def report(message_id: str, entry: Entry) -> Response:
    """A pacs.002 payment status report."""
    reason = ""
    if entry.text is not None:
        code = f"<Rsn><Cd>{entry.code}</Cd></Rsn>" if entry.code else ""
        reason = f"<StsRsnInf>{code}<AddtlInf>{escape(entry.text)}</AddtlInf></StsRsnInf>"
    reference = f"<ClrSysRef>{entry.reference}</ClrSysRef>" if entry.reference else ""
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:pacs.002.001.10"><FIToFIPmtStsRpt>'
        f"<TxInfAndSts><OrgnlInstrId>{escape(message_id)}</OrgnlInstrId>"
        f"<TxSts>{entry.status}</TxSts>{reason}{reference}</TxInfAndSts>"
        "</FIToFIPmtStsRpt></Document>"
    )
    return Response(xml, media_type="application/xml")


def read_transfer(body: bytes) -> tuple[str, str, Decimal]:
    """Message id, account and amount; raises ValueError when the message is not usable."""
    try:
        root = ElementTree.fromstring(body)
        message_id = root.find(f".//{NS}GrpHdr/{NS}MsgId").text
        account = root.find(f".//{NS}CdtrAcct//{NS}Othr/{NS}Id").text
        amount = Decimal(root.find(f".//{NS}IntrBkSttlmAmt").text)
    except (ElementTree.ParseError, AttributeError, TypeError, InvalidOperation) as exc:
        raise ValueError("this is not a pacs.008 message") from exc
    if not message_id or len(message_id) > 35 or not account or amount <= 0:
        raise ValueError("a field is empty or too long")
    return message_id, account, amount


def create_app(
    signatures: SignatureCheck | None = None,
    ledger: Ledger | None = None,
    silence: float = 8.0,
    latency: tuple[float, float] = (0.04, 0.2),
) -> FastAPI:
    app = FastAPI(title="Corridor Router partner simulator", version="0.1.0")
    signatures = signatures or SignatureCheck(None)
    ledger = ledger or Ledger()
    app.state.ledger = ledger

    def check(signed: bytes, signature: str | None) -> None:
        if not signatures.valid(signed, signature):
            raise HTTPException(401, "the signature does not match")

    @app.post("/{partner}/payments")
    async def pay(partner: Partner, request: Request, signature: Signature = None) -> Response:
        body = await request.body()
        check(body, signature)
        try:
            message_id, account, amount = read_transfer(body)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        entry = ledger.receive(partner, message_id, account, amount)
        if entry is None:
            await asyncio.sleep(silence)  # longer than anyone waits
            return Response(status_code=504)
        await asyncio.sleep(random.uniform(*latency))
        return report(message_id, entry)

    @app.get("/{partner}/payments/{message_id}")
    def status(partner: Partner, message_id: str, signature: Signature = None) -> Response:
        check(message_id.encode(), signature)
        try:
            return report(message_id, ledger.status(partner, message_id))
        except KeyError as exc:
            raise HTTPException(404, "this message never arrived") from exc
        except TimeoutError:
            return Response(status_code=504)

    @app.post("/{partner}/payments/{message_id}/cancel")
    def cancel(partner: Partner, message_id: str, signature: Signature = None) -> Response:
        check(message_id.encode(), signature)
        try:
            return report(message_id, ledger.cancel(partner, message_id))
        except TimeoutError:
            return Response(status_code=504)

    @app.get("/{partner}/quotes")
    def quotes(partner: Partner, corridor: str, amount: float) -> dict:
        now = _now()
        try:
            rate = fx.quote(partner, corridor, amount, now)
        except (KeyError, ValueError) as exc:
            raise HTTPException(422, "no rate for this corridor") from exc
        return {"partner": partner, "corridor": corridor, "rate": rate, "asOf": now.isoformat()}

    @app.get("/fx/mid.xml")
    def mid_rates() -> Response:
        return Response(fx.feed_xml(_now()), media_type="application/xml")

    @app.get("/ledger")
    def summary() -> dict:
        return ledger.summary()

    @app.get("/health")
    def health() -> PlainTextResponse:
        return PlainTextResponse("ok")

    return app


def _now() -> datetime:
    return datetime.now(ZoneInfo("Asia/Kolkata"))


def server_options(env: dict[str, str]) -> dict:
    """uvicorn settings: with TLS_CERT set, only clients with a certificate from our CA get in."""
    options: dict = {"host": "0.0.0.0", "port": int(env.get("PORT", "8090")), "access_log": False}
    if env.get("TLS_CERT"):
        options |= {
            "ssl_certfile": env["TLS_CERT"],
            "ssl_keyfile": env["TLS_KEY"],
            "ssl_ca_certs": env["TLS_CLIENT_CA"],
            "ssl_cert_reqs": ssl.CERT_REQUIRED,
        }
    return options


def main() -> None:
    env = dict(os.environ)
    certificate = env.get("SIGNING_CERT")
    app = create_app(
        SignatureCheck(Path(certificate) if certificate else None),
        silence=float(env.get("SILENCE_SECONDS", "8")),
    )
    uvicorn.run(app, **server_options(env))


if __name__ == "__main__":
    main()

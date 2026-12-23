# Author: Animesh Kumar Dubey
import base64
import json
import runpy
import socket
import ssl
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient

from app import fx, main
from app.jws import SignatureCheck
from app.ledger import Ledger
from app.main import create_app, server_options

NS = "urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08"


def pacs008(message_id="p1-1", account="ACC", amount="100.00"):
    return (
        f'<Document xmlns="{NS}"><FIToFICstmrCdtTrf><GrpHdr><MsgId>{message_id}</MsgId></GrpHdr>'
        f'<CdtTrfTxInf><IntrBkSttlmAmt Ccy="EUR">{amount}</IntrBkSttlmAmt><CdtrAcct><Id><Othr>'
        f"<Id>{account}</Id></Othr></Id></CdtrAcct></CdtTrfTxInf></FIToFICstmrCdtTrf></Document>"
    )


@pytest.fixture
def client():
    return TestClient(create_app(silence=0.01, latency=(0, 0)))


def pay(client, message_id="p1-1", account="ACC", partner="atlas-bank", amount="100.00", **kw):
    body = pacs008(message_id, account, amount)
    return client.post(f"/{partner}/payments", content=body, **kw)


def test_a_payment_is_answered_and_repeating_it_changes_nothing(client):
    first = pay(client)
    assert first.status_code == 200 and "<TxSts>ACSC</TxSts>" in first.text
    assert "<ClrSysRef>ATLAS-BANK-" in first.text
    assert pay(client).text == first.text
    assert client.get("/atlas-bank/payments/p1-1").text == first.text
    summary = client.get("/ledger").json()
    assert summary == {
        "messages": 2,
        "message_ids": 1,
        "sent_again": 1,
        "payouts_paid": 1,
        "payouts_paid_twice": [],
    }
    for n in range(2, 60):
        pay(client, f"p1-{n}", partner="summit-rails")
    assert client.get("/ledger").json()["payouts_paid_twice"] == ["p1"]


def test_refusals_carry_iso_codes(client):
    closed = pay(client, "p2-1", "TEST-CLOSED-9").text
    assert "<TxSts>RJCT</TxSts>" in closed and "<Cd>AC04</Cd>" in closed
    assert "<Cd>TM01</Cd>" in pay(client, "p3-1", "TEST-SOFT-FIRST").text
    answers = [pay(client, f"q{i}-1", partner="orbit-wallet", amount="9000") for i in range(300)]
    codes = [a.text.split("<Cd>")[1][:4] if "<Cd>" in a.text else "paid" for a in answers]
    assert {"paid", "TM01", "AC01"} == set(codes)
    assert 0.45 < codes.count("paid") / 300 < 0.7, "large amounts often fail at this partner"


def test_a_silent_partner_paid_and_says_so_when_asked_twice(client):
    assert pay(client, "s-1", "TEST-SILENT").status_code == 504
    assert pay(client, "s-1", "TEST-SILENT").status_code == 504, "still silent"
    assert client.get("/atlas-bank/payments/s-1").status_code == 504
    assert "ACSC" in client.get("/atlas-bank/payments/s-1").text
    assert "ACSC" in client.post("/atlas-bank/payments/s-1/cancel").text, "too late to cancel"


def test_a_lost_message_can_be_cancelled_and_is_refused_afterwards(client):
    assert pay(client, "l-1", "TEST-LOST").status_code == 504
    assert client.get("/atlas-bank/payments/l-1").status_code == 404
    assert "<TxSts>CANC</TxSts>" in client.post("/atlas-bank/payments/l-1/cancel").text
    assert "<TxSts>CANC</TxSts>" in pay(client, "l-1", "TEST-LOST").text


def test_a_held_payment_never_gets_an_answer(client):
    pay(client, "h-1", "TEST-HELD")
    for _ in range(5):
        assert client.get("/atlas-bank/payments/h-1").status_code == 504
    assert client.post("/atlas-bank/payments/h-1/cancel").status_code == 504


@pytest.mark.parametrize(
    "body",
    [
        "not xml",
        "<Document/>",
        pacs008(message_id="x" * 36),
        pacs008(amount="ten"),
        pacs008(amount="-5"),
        pacs008(account=""),
        '<!DOCTYPE d [<!ENTITY e SYSTEM "file:///etc/passwd">]><d>&e;</d>',
    ],
)
def test_unusable_messages_are_refused(client, body):
    assert client.post("/atlas-bank/payments", content=body).status_code == 400


def test_unknown_partners_do_not_exist(client):
    assert pay(client, partner="nobody").status_code == 404


def test_quotes_and_the_rate_feed_agree(client):
    quote = client.get("/harbor-fx/quotes", params={"corridor": "INR-AED", "amount": 1000}).json()
    assert 0.03 < quote["rate"] < 0.05
    for corridor in ("INR-XXX", "nonsense"):
        params = {"corridor": corridor, "amount": 1}
        assert client.get("/harbor-fx/quotes", params=params).status_code == 422
    feed = client.get("/fx/mid.xml").text
    assert "currency='INR'" in feed and "AED" not in feed
    assert client.get("/health").text == "ok"


def test_spreads_follow_the_clock():
    def at(day, hour):
        return datetime(2026, 12, day, hour)

    noon = fx.spread_bps("atlas-bank", "INR-EUR", 100, at(23, 12))
    assert fx.spread_bps("atlas-bank", "INR-EUR", 100, at(23, 23)) == noon + 10
    assert fx.spread_bps("atlas-bank", "INR-EUR", 100, at(23, 7)) == noon + 12
    assert fx.spread_bps("atlas-bank", "INR-EUR", 30_000, at(23, 12)) == noon - 6
    assert fx.spread_bps("atlas-bank", "INR-SGD", 100, at(26, 12)) == noon + 10


def _certificate(name, issuer=None, issuer_key=None, ca=False):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer or subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key((issuer_key or key).public_key()),
            False,
        )
        .add_extension(x509.KeyUsage(True, *[False] * 4, ca, ca, False, False), True)
    )
    return key, builder.sign(issuer_key or key, hashes.SHA256()), subject


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    folder = tmp_path_factory.mktemp("pki")
    ca_key, ca, ca_name = _certificate("test ca", ca=True)
    (folder / "ca.pem").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    for name in ("server", "client"):
        key, certificate, _ = _certificate(name, ca_name, ca_key)
        (folder / f"{name}.pem").write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
        (folder / f"{name}.key").write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
    return folder


def sign(folder, body: bytes, alg="RS256"):
    def b64(data):
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

    key = serialization.load_pem_private_key((folder / "client.key").read_bytes(), None)
    header = b64(json.dumps({"alg": alg}).encode())
    signature = key.sign(f"{header}.{b64(body)}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{header}..{b64(signature)}"


def test_only_signed_messages_are_accepted(pki):
    app = create_app(SignatureCheck(pki / "client.pem"), Ledger(), silence=0, latency=(0, 0))
    client = TestClient(app)
    body = pacs008().encode()
    good = sign(pki, body)

    def send(signature):
        headers = {} if signature is None else {"X-JWS-Signature": signature}
        return pay(client, headers=headers).status_code

    assert send(good) == 200
    header, _, signature = good.split(".")
    for bad in (
        None,
        "x",
        sign(pki, b"another message"),
        sign(pki, body, alg="none"),
        f"{header}.payload.{signature}",
        f"%%%..{signature}",
        "W10..x",
    ):
        assert send(bad) == 401
    assert client.get("/atlas-bank/payments/p1-1").status_code == 401
    ok = client.get("/atlas-bank/payments/p1-1", headers={"X-JWS-Signature": sign(pki, b"p1-1")})
    assert ok.status_code == 200


def test_mutual_tls_keeps_strangers_out(pki, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv("PORT", str(port))
    monkeypatch.setenv("TLS_CERT", str(pki / "server.pem"))
    monkeypatch.setenv("TLS_KEY", str(pki / "server.key"))
    monkeypatch.setenv("TLS_CLIENT_CA", str(pki / "ca.pem"))
    monkeypatch.setenv("SIGNING_CERT", str(pki / "client.pem"))
    servers = []

    def run(app, **options):
        servers.append(uvicorn.Server(uvicorn.Config(app, **options)))
        servers[0].run()

    monkeypatch.setattr(main.uvicorn, "run", run)
    thread = threading.Thread(target=main.main, daemon=True)
    thread.start()
    while not (servers and servers[0].started):
        time.sleep(0.05)
    trusted = ssl.create_default_context(cafile=str(pki / "ca.pem"))
    url = f"https://localhost:{port}/health"
    with pytest.raises(httpx.TransportError), httpx.Client(verify=trusted) as stranger:
        stranger.get(url)
    trusted.load_cert_chain(pki / "client.pem", pki / "client.key")
    with httpx.Client(verify=trusted) as partner:
        assert partner.get(url).text == "ok"
    servers[0].should_exit = True
    thread.join(10)


def test_runs_as_a_command_without_tls(monkeypatch):
    monkeypatch.delenv("SIGNING_CERT", raising=False)
    started = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: started.append(options))
    runpy.run_module("app.main", run_name="__main__")
    assert started == [server_options({})] and "ssl_certfile" not in started[0]

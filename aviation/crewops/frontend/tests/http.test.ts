// Author: Animesh Kumar Dubey
import { describe, expect, it, vi } from 'vitest';
import { ApiError, describeError, HttpApi, NetworkError, type AuthSource } from '../src/api/http';

function setup(answers: (Response | Error)[]) {
  const calls: { url: string; init: RequestInit }[] = [];
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    calls.push({ url, init });
    const next = answers.shift();
    if (!next) throw new Error('no answer left');
    if (next instanceof Error) throw next;
    return next;
  }));
  const auth: AuthSource = { headers: vi.fn(async (renew?: boolean) => ({ Authorization: renew ? 'Bearer new' : 'Bearer old' })), onRejected: vi.fn() };
  return { api: new HttpApi(auth), calls, auth };
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

describe('HTTP client', () => {
  it('calls every path behind the gateway with a bearer token', async () => {
    const { api, calls } = setup(Array.from({ length: 12 }, () => json({})));
    await api.riskBoard();
    await api.scenarios();
    await api.scenario('scn/1');
    await api.openScenario('ORD-1', [
      { risk_id: 'r1', crew_id: 'C1', type: 'DUTY_BREACH', probability: 0.5, pairing_id: 'P', leg_ids: [], cluster_id: 'ORD-1' },
      { risk_id: 'r2', crew_id: 'C1', type: 'DUTY_BREACH', probability: 0.4, pairing_id: 'P', leg_ids: [], cluster_id: 'ORD-1' },
    ]);
    await api.approve('s1', 'o1', 'key-1');
    await api.reject('s1', 'weather is clearing');
    await api.resolve('s1');
    await api.notamQueue();
    await api.confirmNotam('A0412/26');
    await api.correctNotam('A0412/26', { runway: '10L/28R' });
    await api.briefings('ORD PM');
    await api.createBriefing('ORD PM', 'crew');
    expect(calls.map((c) => `${c.init.method} ${c.url}`)).toEqual([
      'GET /api/v1/risks',
      'GET /api/v1/scenarios?limit=100',
      'GET /api/v1/scenarios/scn%2F1',
      'POST /api/v1/scenarios',
      'POST /api/v1/scenarios/s1/approve',
      'POST /api/v1/scenarios/s1/reject',
      'POST /api/v1/scenarios/s1/resolve',
      'GET /notams/review?status=OPEN&limit=100',
      'POST /notams/review/confirm',
      'POST /notams/review/correct',
      'GET /briefings?shift_id=ORD%20PM',
      'POST /briefings',
    ]);
    expect(JSON.parse(calls[3]!.init.body as string)).toEqual({ cluster_id: 'ORD-1', crew_ids: ['C1'], risk_ids: ['r1', 'r2'] });
    expect(calls[4]!.init.headers).toMatchObject({ 'Idempotency-Key': 'key-1', Authorization: 'Bearer old', 'Content-Type': 'application/json' });
    // The id has a slash, which the gateway refuses in a path. The reviewer comes from the token.
    expect(JSON.parse(calls[8]!.init.body as string)).toEqual({ notam_id: 'A0412/26' });
    expect(JSON.parse(calls[9]!.init.body as string)).toEqual({ notam_id: 'A0412/26', fields: { runway: '10L/28R' } });
    expect(calls[0]!.init.headers).not.toHaveProperty('Content-Type');
  });

  it('treats 409 and 422 from an approval as answers', async () => {
    const { api } = setup([json({ outcome: 'REJECTED_VERSION', resolve_required: true }, 409)]);
    await expect(api.approve('s1', 'o1', 'k')).resolves.toMatchObject({ outcome: 'REJECTED_VERSION' });
    // A refusal without a decision, such as a scenario someone else is approving right now, is an error.
    const busy = setup([json({ status: 409, detail: 'a plan of scenario s1 is being applied right now' }, 409)]);
    await expect(busy.api.approve('s1', 'o1', 'k')).rejects.toThrow('a plan of scenario s1 is being applied right now');
  });

  it('renews the token once on 401 and gives up on a second', async () => {
    const first = setup([json({}, 401), json({ items: [] })]);
    await expect(first.api.riskBoard()).resolves.toEqual({ items: [] });
    expect(first.calls[1]!.init.headers).toMatchObject({ Authorization: 'Bearer new' });
    const second = setup([json({}, 401), json({}, 401)]);
    await expect(second.api.riskBoard()).rejects.toMatchObject({ status: 401 });
    expect(second.auth.onRejected).toHaveBeenCalledOnce();
  });

  it('turns failures into readable errors', async () => {
    const { api } = setup([new TypeError('offline'), json({}, 503), json({ detail: 'scenario s1 is APPLIED' }, 409), new Response('nope', { status: 500 })]);
    await expect(api.riskBoard()).rejects.toBeInstanceOf(NetworkError);
    await expect(api.riskBoard()).rejects.toBeInstanceOf(NetworkError);
    await expect(api.resolve('s1')).rejects.toThrow('scenario s1 is APPLIED');
    const error = await api.scenarios().catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).message).toBe('The gateway answered 500.');
  });

  it('says why the gateway or a service behind it did not answer', async () => {
    const degraded = (reason: string) => json({ status: 'DEGRADED', route: 'crew-ops-api', reason, message: 'This part of CrewOps is not answering right now. Try again shortly.' }, 503);
    const { api } = setup([degraded('TIMEOUT'), degraded('CIRCUIT_OPEN'), json({ detail: 'roster-service unavailable' }, 502),
      new Response('<html>502</html>', { status: 502 })]);
    await expect(api.approve('s1', 'o1', 'k')).rejects.toThrow('crew-ops-api took too long to answer. The work may still finish, so look again before you repeat it.');
    await expect(api.riskBoard()).rejects.toThrow('This part of CrewOps is not answering right now. Try again shortly. (crew-ops-api, CIRCUIT_OPEN)');
    await expect(api.resolve('s1')).rejects.toThrow('roster-service unavailable');
    await expect(api.riskBoard()).rejects.toBeInstanceOf(NetworkError);
  });

  it('reads problem details and FastAPI errors', () => {
    expect(describeError(409, { title: 'Conflict' })).toBe('Conflict');
    expect(describeError(422, { detail: { error: 'runway does not belong to KORD' } })).toBe('runway does not belong to KORD');
    expect(describeError(403, {})).toBe('Your role does not allow this.');
    expect(describeError(404, null)).toBe('Not found.');
    expect(describeError(422, { detail: { other: 1 } })).toBe('The gateway answered 422.');
  });
});

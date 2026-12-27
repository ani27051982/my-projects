// Author: Animesh Kumar Dubey
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, NetworkError } from '../src/api/http';
import type { Attempt } from '../src/api/types';
import { AnswerSaver, type SaverState } from '../src/student/answerSaver';
import { draftStore, type DraftStore } from '../src/student/browserStore';
import { attemptWith } from './support';

const texts = (drafts: DraftStore) => Object.fromEntries(Object.entries(drafts.read()).map(([id, { text }]) => [id, text]));
const conflict = () => new ApiError(409, 'CONFLICT', 'stale sequence');

function setUp(initial: Attempt = attemptWith()) {
  const states: SaverState[] = [];
  const save = vi.fn(async (questionId: string, answer: string, sequence: number) =>
    attemptWith({ sequence, answers: { [questionId]: answer } }));
  const reload = vi.fn(async () => attemptWith());
  const onAttempt = vi.fn();
  const drafts = draftStore(initial.attempt_id);
  const saver = new AnswerSaver({ attempt: initial, drafts, save, reload, onAttempt, onState: (state) => states.push(state) });
  return { saver, save, reload, onAttempt, drafts, states, phase: () => states.at(-1)?.phase };
}

beforeEach(() => { vi.useFakeTimers(); vi.spyOn(Math, 'random').mockReturnValue(1); });

const draft = (text: string | null, expected: string, others: string[] = []) => ({ text, expected: [expected], others });

/** One attempt on a server that takes a save only with a higher sequence, and a second computer that writes to it. */
function setUpTwoComputers(initial = attemptWith()) {
  let stored = initial;
  let way: 'open' | 'cut' | 'answer lost' = 'open';
  const save = vi.fn(async (questionId: string, answer: string, sequence: number) => {
    if (way === 'cut') throw new NetworkError();
    if (sequence <= stored.sequence) throw conflict();
    stored = { ...stored, sequence, answers: { ...stored.answers, [questionId]: answer } };
    if (way === 'answer lost') throw new NetworkError();
    return stored;
  });
  const reload = vi.fn(async () => {
    if (way !== 'open') throw new NetworkError();
    return stored;
  });
  const states: SaverState[] = [];
  const drafts = draftStore('a-1');
  const open = () => new AnswerSaver({ attempt: stored, drafts, save, reload, onAttempt: vi.fn(), onState: (state) => states.push(state) });
  return {
    saver: open(), open, save, drafts, states, stored: () => stored.answers,
    connection: (next: typeof way) => { way = next; },
    elsewhere: (text: string, sequence: number) => { stored = { ...stored, sequence, answers: { ...stored.answers, 'q-2': text } }; },
    others: () => states.at(-1)?.others,
  };
}

describe('an answer that was also written on another computer', () => {
  it('stays, and the text from here is kept for the student', async () => {
    const { saver, save, stored, elsewhere, others, drafts, states } = setUpTwoComputers();
    elsewhere('The whole answer', 2);
    saver.edit('q-2', 'Half a sen');
    saver.edit('q-1', 'Red');
    await expect(saver.flush()).resolves.toBe(false);
    expect(stored()).toEqual({ 'q-1': 'Red', 'q-2': 'The whole answer' });
    expect(save.mock.calls.filter(([, text]) => text === 'Half a sen')).toHaveLength(1);
    expect(others()).toEqual({ 'q-2': ['Half a sen'] });
    expect(saver.unsavedText('q-2')).toBeUndefined();
    expect(saver.hasUnsaved).toBe(true);
    expect(drafts.read()).toMatchObject({ 'q-2': { text: null, others: ['Half a sen'] } });
    expect(states.at(-1)?.phase).toBe('saved');
    await expect(saver.flush()).resolves.toBe(false);
  });

  it('stays although many tries offline put the numbers here ahead of the server', async () => {
    const { saver, stored, elsewhere, connection, others } = setUpTwoComputers();
    connection('cut');
    saver.edit('q-2', 'Half a sen');
    await vi.advanceTimersByTimeAsync(60_000);
    elsewhere('Whole', 1);
    connection('open');
    await vi.advanceTimersByTimeAsync(60_000);
    expect(stored()).toEqual({ 'q-2': 'Whole' });
    expect(others()).toEqual({ 'q-2': ['Half a sen'] });
    elsewhere('Whole and more', 2); // and the numbers here are still ahead
    saver.edit('q-2', 'Whole, typed here');
    await vi.advanceTimersByTimeAsync(60_000);
    expect(stored()).toEqual({ 'q-2': 'Whole and more' });
    expect(others()).toEqual({ 'q-2': ['Half a sen', 'Whole, typed here'] });
  });

  it('stays after a refresh, also over a draft that an earlier version of the page left', async () => {
    sessionStorage.setItem('northstar.drafts.a-1', JSON.stringify({ 'q-2': 'Half a sen' }));
    const { saver, save, others } = setUpTwoComputers(attemptWith({ sequence: 2, answers: { 'q-2': 'The whole answer' } }));
    saver.sendNow();
    await vi.advanceTimersByTimeAsync(5_000);
    expect(save).not.toHaveBeenCalled();
    expect(others()).toEqual({ 'q-2': ['Half a sen'] });
  });

  it('can be exchanged with one press and back, and the other version can be dropped', async () => {
    draftStore('a-1').write({ 'q-2': draft(null, '', ['Mine', 'Mine too']) });
    const { saver, stored, others, drafts } = setUpTwoComputers(attemptWith({ sequence: 2, answers: { 'q-2': 'Theirs' } }));
    saver.use('q-2', 'Mine');
    await vi.advanceTimersByTimeAsync(800);
    expect(stored()).toEqual({ 'q-2': 'Mine' });
    expect(others()).toEqual({ 'q-2': ['Mine too', 'Theirs'] });
    saver.use('q-2', 'Theirs');
    await vi.advanceTimersByTimeAsync(800);
    expect(stored()).toEqual({ 'q-2': 'Theirs' });
    saver.discard('q-2', 'Mine');
    saver.discard('q-2', 'Mine too');
    expect(others()).toEqual({});
    expect(drafts.read()).toEqual({});
    await expect(saver.flush()).resolves.toBe(true);
  });

  it('keeps nothing for an answer that was empty', async () => {
    draftStore('a-1').write({ 'q-2': draft(null, '', ['Mine']) });
    const { saver, stored, others } = setUpTwoComputers(attemptWith({ sequence: 2, answers: { 'q-2': '' } }));
    saver.use('q-2', 'Mine');
    await saver.flush();
    expect(stored()).toEqual({ 'q-2': 'Mine' });
    expect(others()).toEqual({});
    saver.close();
    saver.use('q-2', 'late');
    expect(saver.unsavedText('q-2')).toBeUndefined();
  });

  it('is not mistaken for a save from here whose answer was lost, also after a refresh', async () => {
    const { saver, open, stored, connection, others } = setUpTwoComputers();
    connection('answer lost');
    saver.edit('q-2', 'One');
    await vi.advanceTimersByTimeAsync(800);
    saver.edit('q-2', 'One two');
    connection('open');
    saver.close();
    const next = open();
    next.sendNow();
    await vi.advanceTimersByTimeAsync(5_000);
    expect(stored()).toEqual({ 'q-2': 'One two' });
    expect(others()).toEqual({});
  });

  it('sends a text again when an older one from here may still be on its way', async () => {
    const { saver, save, connection } = setUpTwoComputers(attemptWith({ sequence: 1, answers: { 'q-2': 'Old' } }));
    connection('cut');
    saver.edit('q-2', 'New');
    await vi.advanceTimersByTimeAsync(800);
    saver.edit('q-2', 'Old');
    connection('open');
    await vi.advanceTimersByTimeAsync(5_000);
    expect(save).toHaveBeenLastCalledWith('q-2', 'Old', 3);
  });

  it('is taken from the newest state of the server, whichever arrives last', async () => {
    const { saver, stored, others } = setUpTwoComputers();
    saver.edit('q-2', 'New');
    await vi.advanceTimersByTimeAsync(800);
    expect(saver.take(attemptWith({ sequence: 0 }))).toBe(false);
    saver.edit('q-2', 'New and more');
    expect(saver.take(attemptWith({ sequence: 5, answers: { 'q-2': 'Theirs' } }))).toBe(true);
    expect(others()).toEqual({ 'q-2': ['New and more'] });
    saver.edit('q-2', 'Theirs and more');
    saver.take(attemptWith({ sequence: 6, answers: { 'q-2': 'Theirs again' } }));
    expect(others()).toEqual({ 'q-2': ['New and more', 'Theirs and more'] });
    expect(stored()).toEqual({ 'q-2': 'New' });
  });

  it('is not hidden by an older state that comes with the late answer to a save', async () => {
    const { saver, save, onAttempt, states } = setUp(attemptWith({ sequence: 1, answers: { 'q-2': 'Old' } }));
    let answer: (attempt: Attempt) => void = () => undefined;
    save.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
    saver.edit('q-1', 'Red');
    await vi.advanceTimersByTimeAsync(800);
    saver.take(attemptWith({ sequence: 3, answers: { 'q-1': 'Red', 'q-2': 'Written elsewhere' } }));
    answer(attemptWith({ sequence: 2, answers: { 'q-1': 'Red', 'q-2': 'Old' } }));
    await vi.advanceTimersByTimeAsync(0);
    expect(onAttempt).not.toHaveBeenCalled();
    expect(saver.hasUnsaved).toBe(false);
    expect(states.at(-1)?.phase).toBe('saved');
    expect(states.at(-1)?.savedAt).not.toBeNull();
  });

  it('stays the one that newer typing is compared with when a save is answered late', async () => {
    const { saver, save, states } = setUp();
    let answer: (attempt: Attempt) => void = () => undefined;
    save.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
    saver.edit('q-2', 'Mine');
    await vi.advanceTimersByTimeAsync(800);
    const theirs = attemptWith({ sequence: 3, answers: { 'q-2': 'Theirs' } });
    saver.take(theirs);
    saver.edit('q-2', 'Theirs and more');
    answer(attemptWith({ sequence: 1, answers: { 'q-2': 'Mine' } }));
    await vi.advanceTimersByTimeAsync(0);
    saver.take(theirs);
    expect(saver.unsavedText('q-2')).toBe('Theirs and more');
    expect(states.at(-1)?.others).toEqual({ 'q-2': ['Mine'] });
  });

  it('goes on trying when the server refuses to show the attempt', async () => {
    const { saver, save, reload, phase } = setUp();
    save.mockRejectedValueOnce(conflict());
    reload.mockRejectedValueOnce(new ApiError(403, 'FORBIDDEN', 'not now'));
    saver.edit('q-2', 'mine');
    await vi.advanceTimersByTimeAsync(3_000);
    expect(save).toHaveBeenCalledTimes(2);
    expect(phase()).toBe('saved');
  });

  it('changes nothing here after the page was closed', async () => {
    const { saver, save, reload, onAttempt } = setUp();
    let answer: (attempt: Attempt) => void = () => undefined;
    save.mockRejectedValueOnce(conflict());
    reload.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
    saver.edit('q-2', 'mine');
    await vi.advanceTimersByTimeAsync(800);
    saver.close();
    answer(attemptWith({ sequence: 3, answers: { 'q-2': 'Theirs' } }));
    await vi.advanceTimersByTimeAsync(5_000);
    expect(save).toHaveBeenCalledTimes(1);
    expect(onAttempt).not.toHaveBeenCalled();
  });
});

describe('answer saver', () => {
  it('waits for a pause in typing and sends only the newest text', async () => {
    const { saver, save, phase } = setUp();
    saver.edit('q-2', 'a');
    await vi.advanceTimersByTimeAsync(500);
    saver.edit('q-2', 'ab');
    await vi.advanceTimersByTimeAsync(799);
    expect(save).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(save.mock.calls).toEqual([['q-2', 'ab', 1]]);
    expect(phase()).toBe('saved');
    expect(saver.hasUnsaved).toBe(false);
  });

  it('saves at least every five seconds while someone never stops typing', async () => {
    const { saver, save } = setUp();
    for (let i = 0; i < 12; i += 1) {
      saver.edit('q-2', 'x'.repeat(i + 1));
      await vi.advanceTimersByTimeAsync(500);
    }
    expect(save).toHaveBeenCalled();
  });

  it('keeps one save in flight and sends later text with a higher sequence', async () => {
    const { saver, save } = setUp(attemptWith({ sequence: 4 }));
    let finish: (attempt: Attempt) => void = () => undefined;
    save.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    saver.edit('q-2', 'first');
    await vi.advanceTimersByTimeAsync(800);
    saver.edit('q-2', 'second');
    saver.edit('q-1', 'Red');
    await vi.advanceTimersByTimeAsync(3_000);
    expect(save).toHaveBeenCalledTimes(1);
    finish(attemptWith({ sequence: 5 }));
    await vi.advanceTimersByTimeAsync(0);
    expect(save.mock.calls).toEqual([['q-2', 'first', 5], ['q-2', 'second', 6], ['q-1', 'Red', 7]]);
  });

  it('retries with growing waits while offline, then saves', async () => {
    const { saver, save, phase, drafts } = setUp();
    save.mockRejectedValueOnce(new NetworkError()).mockRejectedValueOnce(new ApiError(503, 'UNKNOWN', 'busy'));
    saver.edit('q-2', 'kept');
    await vi.advanceTimersByTimeAsync(800);
    expect(phase()).toBe('retrying');
    expect(texts(drafts)).toEqual({ 'q-2': 'kept' });
    await vi.advanceTimersByTimeAsync(1_000);
    expect(save).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1_999);
    expect(save).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(save.mock.calls.map(([, , sequence]) => sequence)).toEqual([1, 2, 3]);
    expect(phase()).toBe('saved');
    expect(drafts.read()).toEqual({});
  });

  it('continues from the server sequence after a conflict without losing text', async () => {
    const { saver, save, reload, onAttempt } = setUp();
    save.mockRejectedValueOnce(conflict());
    reload.mockResolvedValueOnce(attemptWith({ sequence: 9, answers: { 'q-1': 'Blue' } }));
    saver.edit('q-2', 'mine');
    await vi.advanceTimersByTimeAsync(800);
    expect(save.mock.calls).toEqual([['q-2', 'mine', 1], ['q-2', 'mine', 10]]);
    expect(onAttempt).toHaveBeenCalledWith(expect.objectContaining({ answers: { 'q-1': 'Blue' } }));
  });

  it('backs off when conflicts do not end or the attempt cannot be read again', async () => {
    const { saver, save, reload, phase } = setUp();
    save.mockRejectedValue(conflict());
    saver.edit('q-2', 'mine');
    await vi.advanceTimersByTimeAsync(800);
    expect(save).toHaveBeenCalledTimes(4);
    expect(phase()).toBe('retrying');
    reload.mockRejectedValue(new NetworkError());
    await vi.advanceTimersByTimeAsync(1_000);
    expect(save).toHaveBeenCalledTimes(4); // not without knowing what the server has now
    expect(phase()).toBe('retrying');
    expect(saver.unsavedText('q-2')).toBe('mine');
    reload.mockResolvedValue(attemptWith());
    await vi.advanceTimersByTimeAsync(2_000);
    expect(save).toHaveBeenCalledTimes(8);
  });

  it('stops when the server has closed the attempt', async () => {
    const { saver, save, reload, onAttempt } = setUp();
    save.mockRejectedValue(conflict());
    reload.mockResolvedValue(attemptWith({ status: 'submitted' }));
    saver.edit('q-2', 'late');
    const flushed = saver.flush();
    await vi.advanceTimersByTimeAsync(5_000);
    await expect(flushed).resolves.toBe(false);
    expect(save).toHaveBeenCalledTimes(1);
    expect(onAttempt).toHaveBeenCalledWith(expect.objectContaining({ status: 'submitted' }));
    saver.edit('q-2', 'ignored');
    await expect(saver.flush()).resolves.toBe(false);
  });

  it('flushes at once, and says so when that fails', async () => {
    const { saver, save } = setUp();
    await expect(saver.flush()).resolves.toBe(true);
    saver.edit('q-2', 'now');
    await expect(saver.flush()).resolves.toBe(true);
    expect(save).toHaveBeenCalledTimes(1);
    save.mockRejectedValueOnce(new NetworkError());
    saver.edit('q-2', 'later');
    await expect(saver.flush()).resolves.toBe(false);
    await expect(saver.flush()).resolves.toBe(true);
    expect(save).toHaveBeenLastCalledWith('q-2', 'later', 3);
  });

  it('keeps refused text, explains why, and tries again after a change', async () => {
    const { saver, save, states, drafts } = setUp();
    save.mockRejectedValueOnce(new ApiError(400, 'INVALID_REQUEST', 'answer is too long'));
    saver.edit('q-2', 'too long');
    await expect(saver.flush()).resolves.toBe(false);
    expect(states.at(-1)?.rejected).toEqual({ 'q-2': 'Answer is too long.' });
    expect(saver.unsavedText('q-2')).toBe('too long');
    expect(texts(drafts)).toEqual({ 'q-2': 'too long' });
    saver.edit('q-2', 'short');
    await expect(saver.flush()).resolves.toBe(true);
    expect(states.at(-1)?.rejected).toEqual({});
  });

  it('sends drafts left by a refresh, unless the server already has them', async () => {
    draftStore('a-1').write({ 'q-1': draft('Red', ''), 'q-2': draft('half a sentence', '') });
    const { saver, save } = setUp(attemptWith({ sequence: 3, answers: { 'q-1': 'Red' } }));
    saver.sendNow();
    await vi.advanceTimersByTimeAsync(0);
    expect(save.mock.calls).toEqual([['q-2', 'half a sentence', 4]]);
  });

  it('leaves the draft store alone once closed', async () => {
    const { saver, onAttempt, drafts } = setUp();
    saver.edit('q-2', 'unmounting');
    saver.sendNow();
    saver.close();
    await vi.advanceTimersByTimeAsync(0);
    expect(saver.take(attemptWith({ sequence: 1, answers: { 'q-2': 'unmounting' } }))).toBe(false);
    expect(onAttempt).not.toHaveBeenCalled();
    expect(texts(drafts)).toEqual({ 'q-2': 'unmounting' });
  });

  it('does not retry a save that fails after it was closed', async () => {
    const { saver, save, states, drafts } = setUp();
    let fail: (error: Error) => void = () => undefined;
    save.mockImplementationOnce(() => new Promise((_resolve, reject) => { fail = reject; }));
    saver.edit('q-2', 'leaving');
    const flushed = saver.flush();
    saver.close();
    await expect(flushed).resolves.toBe(false);
    const before = states.length;
    fail(new NetworkError());
    await vi.advanceTimersByTimeAsync(60_000);
    expect(save).toHaveBeenCalledTimes(1);
    expect(states).toHaveLength(before);
    expect(texts(drafts)).toEqual({ 'q-2': 'leaving' });
  });

  it('sends newer text although the older one was refused', async () => {
    const { saver, save, states, phase } = setUp();
    let refuse: (error: Error) => void = () => undefined;
    save.mockImplementationOnce(() => new Promise((_resolve, reject) => { refuse = reject; }));
    saver.edit('q-2', 'too long');
    await vi.advanceTimersByTimeAsync(800);
    saver.edit('q-2', 'short');
    refuse(new ApiError(400, 'INVALID_REQUEST', 'answer is too long'));
    await vi.advanceTimersByTimeAsync(800);
    expect(save).toHaveBeenLastCalledWith('q-2', 'short', 2);
    expect(phase()).toBe('saved');
    expect(states.every(({ rejected }) => Object.keys(rejected).length === 0)).toBe(true);
  });

  it('keeps refused text in the drafts while other answers are saved', async () => {
    const { saver, save, drafts } = setUp();
    save.mockRejectedValueOnce(new ApiError(400, 'INVALID_REQUEST', 'answer is too long'));
    saver.edit('q-2', 'too long');
    await saver.flush();
    saver.edit('q-1', 'Red');
    expect(texts(drafts)).toEqual({ 'q-2': 'too long', 'q-1': 'Red' });
    await expect(saver.flush()).resolves.toBe(false);
    expect(texts(drafts)).toEqual({ 'q-2': 'too long' });
  });
});

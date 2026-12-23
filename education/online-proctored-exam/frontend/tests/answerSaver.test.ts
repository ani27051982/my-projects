// Author: Animesh Kumar Dubey
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, NetworkError } from '../src/api/http';
import type { Attempt } from '../src/api/types';
import { AnswerSaver, type SaverState } from '../src/student/answerSaver';
import { draftStore } from '../src/student/browserStore';
import { attemptWith } from './support';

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
    expect(drafts.read()).toEqual({ 'q-2': 'kept' });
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
    expect(save).toHaveBeenCalledTimes(5);
    expect(saver.unsavedText('q-2')).toBe('mine');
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
    expect(drafts.read()).toEqual({ 'q-2': 'too long' });
    saver.edit('q-2', 'short');
    await expect(saver.flush()).resolves.toBe(true);
    expect(states.at(-1)?.rejected).toEqual({});
  });

  it('sends drafts left by a refresh, unless the server already has them', async () => {
    draftStore('a-1').write({ 'q-1': 'Red', 'q-2': 'half a sentence' });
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
    expect(onAttempt).not.toHaveBeenCalled();
    expect(drafts.read()).toEqual({ 'q-2': 'unmounting' });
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
    expect(drafts.read()).toEqual({ 'q-2': 'leaving' });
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
    expect(drafts.read()).toEqual({ 'q-2': 'too long', 'q-1': 'Red' });
    await expect(saver.flush()).resolves.toBe(false);
    expect(drafts.read()).toEqual({ 'q-2': 'too long' });
  });
});

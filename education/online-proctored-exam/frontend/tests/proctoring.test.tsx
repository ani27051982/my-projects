// Author: Animesh Kumar Dubey
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useRef } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { MeasuredWindow, ProctorSession, ProctorWindow } from '../src/api/types';
import { ServerClock } from '../src/lib/clock';
import { CameraCheck } from '../src/proctoring/CameraCheck';
import { ConsentForm, NO_CONSENT } from '../src/proctoring/ConsentForm';
import { FaceReader } from '../src/proctoring/faceReader';
import { mediaProblem } from '../src/proctoring/sensor';
import { ProctorMonitor, type Readings } from '../src/proctoring/monitor';
import { ProctorPanel } from '../src/proctoring/ProctorPanel';
import { useProctoring } from '../src/proctoring/useProctoring';
import { WindowSender } from '../src/proctoring/windowSender';
import { Answer, fakeServer, fakeStream, notice, offline, refuse, renderAs, sessionWith } from './support';

/** The only things a window may hold. Anything else would be a leak. */
const ALLOWED_KEYS = [
  'camera_seconds', 'duration_seconds', 'face_missing_seconds', 'focus_away_seconds', 'focus_loss_count',
  'fullscreen_exit_count', 'gaze_away_seconds', 'low_light_seconds', 'microphone_seconds', 'multiple_faces_seconds',
  'network_drop_count', 'paste_count', 'sequence', 'started_at', 'typing_rhythm_shift', 'typing_seconds', 'voice_seconds',
];

const EMPTY = { faces: 1, luminance: 120, direction: { horizontal: 0, vertical: 0 } };
let workers: FakeWorker[] = [];
class FakeWorker {
  static reading: object | null = EMPTY;
  static starts = true;
  onmessage: ((event: { data: unknown }) => void) | null = null;
  onerror: (() => void) | null = null;
  terminate = vi.fn();
  constructor() {
    workers.push(this);
    setTimeout(() => (FakeWorker.starts ? this.onmessage?.({ data: { type: 'ready' } }) : this.onerror?.()), 0);
  }
  postMessage() {
    const data = FakeWorker.reading ? { type: 'reading', reading: FakeWorker.reading } : { type: 'failed' };
    setTimeout(() => this.onmessage?.({ data }), 5);
  }
}

let audio: { state: string; close: ReturnType<typeof vi.fn>; resume: ReturnType<typeof vi.fn> }[] = [];
let loudness = () => -90;
class FakeAudioContext {
  sampleRate = 48_000;
  state = 'running';
  close = vi.fn(async () => undefined);
  resume = vi.fn(async () => { this.state = 'running'; });
  constructor() { audio.push(this); }
  createAnalyser() {
    return { frequencyBinCount: 1024, getFloatFrequencyData: (out: Float32Array) => out.fill(-120).fill(loudness(), 13, 145) };
  }
  createMediaStreamSource() { return { connect: vi.fn() }; }
}

let camera = fakeStream('video');
let microphone = fakeStream('audio');
const getUserMedia = vi.fn();

beforeEach(() => {
  workers = [];
  audio = [];
  loudness = () => -90;
  FakeWorker.reading = EMPTY;
  FakeWorker.starts = true;
  camera = fakeStream('video');
  microphone = fakeStream('audio');
  getUserMedia.mockReset().mockImplementation(async (wanted: MediaStreamConstraints) => (wanted.video ? camera.stream : microphone.stream));
  vi.stubGlobal('Worker', FakeWorker);
  vi.stubGlobal('AudioContext', FakeAudioContext);
  vi.stubGlobal('createImageBitmap', vi.fn(async () => ({ close: vi.fn() })));
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia } });
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined);
  vi.spyOn(document, 'hasFocus').mockReturnValue(true);
});

function monitorFor(session: Partial<ProctorSession>) {
  const answers = document.createElement('div');
  answers.innerHTML = '<textarea></textarea><input type="radio">';
  document.body.replaceChildren(answers);
  const sent: ProctorWindow[] = [];
  let readings: Readings = {};
  const monitor = new ProctorMonitor({
    session: sessionWith(session), answers, toIso: (at) => new Date(at).toISOString(),
    send: async (window) => { sent.push(window); }, onReadings: (now) => { readings = now; },
  });
  return { monitor, sent, answers, text: answers.querySelector('textarea') as HTMLTextAreaElement, readings: () => readings };
}

const ALL = { camera: true, microphone: true, keystrokes: true, active_signals: ['browser', 'camera', 'microphone', 'keystrokes'] } as const;
const all = () => ({ ...ALL, active_signals: [...ALL.active_signals] });

describe('monitor', () => {
  beforeEach(() => { vi.useFakeTimers(); });

  it('measures every active signal and sends numbers only, after the windows already received', async () => {
    let tick = 0;
    loudness = () => (++tick < 20 ? -90 : tick % 5 === 0 ? -85 : -45 - (tick % 3) * 5);
    const { monitor, sent, text } = monitorFor({ ...all(), windows_received: 7 });
    void monitor.start();
    await vi.advanceTimersByTimeAsync(1_000);
    fireEvent.keyDown(text, { key: 's', code: 'KeyS' });
    await vi.advanceTimersByTimeAsync(200);
    fireEvent.keyUp(text, { key: 's', code: 'KeyS' });
    fireEvent.keyDown(text, { key: 'x', code: 'KeyX' });
    fireEvent.keyDown(text, { key: 'x', code: 'KeyX', repeat: true });
    text.dispatchEvent(new Event('paste', { bubbles: true }));
    await vi.advanceTimersByTimeAsync(14_000);
    expect(sent).toHaveLength(1);
    expect(Object.keys(sent[0] as object).sort()).toEqual(ALLOWED_KEYS);
    for (const [key, value] of Object.entries(sent[0] as object)) {
      if (key !== 'started_at') expect(value).toBeTypeOf('number');
    }
    expect(sent[0]).toMatchObject({ sequence: 8, duration_seconds: 15, paste_count: 1, typing_seconds: 0.2 });
    expect(sent[0]?.camera_seconds).toBeGreaterThan(12);
    expect(sent[0]?.microphone_seconds).toBeGreaterThan(14);
    expect(sent[0]?.voice_seconds).toBeGreaterThan(8);
    monitor.stop();
    expect(camera.track.stop).toHaveBeenCalled();
    expect(microphone.track.stop).toHaveBeenCalled();
    expect(workers[0]?.terminate).toHaveBeenCalled();
    expect(audio[0]?.close).toHaveBeenCalled();
  });

  it('starts only what the server lists, whatever was agreed to', async () => {
    const { monitor, readings } = monitorFor({ ...all(), active_signals: ['browser'] });
    await monitor.start();
    expect(getUserMedia).not.toHaveBeenCalled();
    expect(Object.keys(readings())).toEqual(['browser']);
    monitor.stop();
  });

  it('counts one loss when a tab switch fires two events, and notes full screen and network', async () => {
    const { monitor, sent, readings } = monitorFor({});
    await monitor.start();
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    window.dispatchEvent(new Event('blur'));
    document.dispatchEvent(new Event('visibilitychange'));
    await vi.advanceTimersByTimeAsync(4_000);
    hidden.mockReturnValue(false);
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('focus'));
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, value: document.body });
    document.dispatchEvent(new Event('fullscreenchange'));
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, value: null });
    document.dispatchEvent(new Event('fullscreenchange'));
    window.dispatchEvent(new Event('offline'));
    await vi.advanceTimersByTimeAsync(11_000);
    expect(sent[0]).toMatchObject({ focus_loss_count: 1, focus_away_seconds: 4, fullscreen_exit_count: 1, network_drop_count: 1 });
    expect(readings().browser?.note).toBe('You left this page 1 time.');
    monitor.stop();
    window.dispatchEvent(new Event('blur'));
    expect(readings()).toEqual({});
  });

  it('stops a camera that opens after the monitor stopped', async () => {
    let open: (stream: MediaStream) => void = () => undefined;
    getUserMedia.mockImplementation(() => new Promise((resolve) => { open = resolve; }));
    for (const signal of ['camera', 'microphone'] as const) {
      const { monitor } = monitorFor({ active_signals: ['browser', signal] });
      void monitor.start();
      monitor.stop();
      const late = fakeStream('video');
      open(late.stream);
      await vi.advanceTimersByTimeAsync(0);
      expect(late.track.stop).toHaveBeenCalled();
    }
  });

  it('closes the camera and the face model when it stops while they are being started', async () => {
    let play: () => void = () => undefined;
    vi.mocked(HTMLMediaElement.prototype.play).mockImplementationOnce(() => new Promise((resolve) => { play = resolve; }));
    const { monitor, readings } = monitorFor({ active_signals: ['browser', 'camera'] });
    void monitor.start();
    await vi.advanceTimersByTimeAsync(10);
    monitor.stop();
    play();
    await vi.advanceTimersByTimeAsync(2_000);
    expect(camera.track.stop).toHaveBeenCalled();
    expect(workers.filter(({ terminate }) => terminate.mock.calls.length === 0)).toEqual([]);
    expect(readings()).toEqual({});
  });

  it('says nothing about a device question that is answered with no after the monitor stopped', async () => {
    let refuseDevice: (error: Error) => void = () => undefined;
    getUserMedia.mockImplementation(() => new Promise((_resolve, reject) => { refuseDevice = reject; }));
    for (const signal of ['camera', 'microphone'] as const) {
      const { monitor, readings } = monitorFor({ active_signals: ['browser', signal] });
      void monitor.start();
      monitor.stop();
      refuseDevice(new DOMException('no', 'NotAllowedError'));
      await vi.advanceTimersByTimeAsync(0);
      expect(readings()).toEqual({});
    }
  });

  it('uses no picture that was still being read when it stopped', async () => {
    const { monitor, sent, readings } = monitorFor({ active_signals: ['browser', 'camera'] });
    void monitor.start();
    await vi.advanceTimersByTimeAsync(1);
    expect(createImageBitmap).toHaveBeenCalledOnce();
    monitor.stop();
    await vi.advanceTimersByTimeAsync(5_000);
    expect(readings()).toEqual({});
    expect(createImageBitmap).toHaveBeenCalledOnce();
    expect(sent).toEqual([]);
  });

  it('uses no reading that arrives in the same moment as the stop', async () => {
    const { monitor, sent, readings } = monitorFor({ active_signals: ['browser', 'camera'] });
    void monitor.start();
    await vi.advanceTimersByTimeAsync(1);
    workers[0]?.onmessage?.({ data: { type: 'reading', reading: EMPTY } });
    monitor.stop();
    await vi.advanceTimersByTimeAsync(5_000);
    expect(readings()).toEqual({});
    expect(createImageBitmap).toHaveBeenCalledOnce();
    expect(sent).toEqual([]);
  });

  it('measures nothing when the server lists nothing, and has no camera to teach', async () => {
    const { monitor, sent, readings, text } = monitorFor({ active_signals: [] });
    await monitor.start();
    window.dispatchEvent(new Event('blur'));
    text.dispatchEvent(new Event('paste', { bubbles: true }));
    fireEvent.keyDown(text, { key: 's' });
    monitor.recalibrateCamera();
    await vi.advanceTimersByTimeAsync(15_000);
    expect(readings()).toEqual({});
    expect(sent[0]).toMatchObject({ focus_loss_count: 0, paste_count: 0, typing_seconds: 0 });
  });

  it('counts the time away up to the moment it stops', async () => {
    const { monitor, sent } = monitorFor({});
    await monitor.start();
    await vi.advanceTimersByTimeAsync(2_000);
    vi.mocked(document.hasFocus).mockReturnValue(false);
    window.dispatchEvent(new Event('blur'));
    await vi.advanceTimersByTimeAsync(3_000);
    monitor.stop();
    await vi.advanceTimersByTimeAsync(0);
    expect(sent).toEqual([expect.objectContaining({ duration_seconds: 5, focus_loss_count: 1, focus_away_seconds: 3 })]);
  });

  it('compares the typing rhythm once it knows it, and takes no times from other controls', async () => {
    const { monitor, sent, answers, text, readings } = monitorFor({ active_signals: ['browser', 'keystrokes'] });
    const radio = answers.querySelector('input') as HTMLInputElement;
    await monitor.start();
    expect(readings().keystrokes?.note).toContain('Learning your usual typing rhythm');
    for (let i = 0; i < 220; i += 1) {
      fireEvent.keyDown(text, { key: 'a' });
      await vi.advanceTimersByTimeAsync(30);
      // Taken as the release of the key in the text, this would look like a much shorter press.
      if (i > 160) fireEvent.keyUp(radio, { key: 'a' });
      await vi.advanceTimersByTimeAsync(60);
      fireEvent.keyUp(text, { key: 'a' });
    }
    expect(readings().keystrokes?.note).toContain('Comparing your typing rhythm');
    fireEvent.keyDown(radio, { key: 'ArrowDown' });
    monitor.stop();
    await vi.advanceTimersByTimeAsync(0);
    expect(sent.map(({ typing_rhythm_shift }) => typing_rhythm_shift)).toEqual([0, 0]);
    expect(sent.reduce((sum, { typing_seconds }) => sum + typing_seconds, 0)).toBeCloseTo(219 * 0.09, 0);
  });

  it('goes on without a device that is refused, missing, ended or broken', async () => {
    getUserMedia.mockRejectedValue(new DOMException('no', 'NotAllowedError'));
    const refused = monitorFor(all());
    void refused.monitor.start();
    await vi.advanceTimersByTimeAsync(10);
    expect(refused.readings().camera).toMatchObject({ status: 'unavailable', note: expect.stringContaining('no permission') });
    expect(refused.readings().microphone?.status).toBe('unavailable');
    expect(refused.readings().browser?.status).toBe('on');
    refused.monitor.stop();
    expect(mediaProblem(new DOMException('', 'NotFoundError'), 'camera')).toContain('No camera was found');
    expect(mediaProblem('odd', 'camera')).toContain('could not be started');

    getUserMedia.mockImplementation(async (wanted: MediaStreamConstraints) => (wanted.video ? camera.stream : microphone.stream));
    const ended = monitorFor(all());
    void ended.monitor.start();
    await vi.advanceTimersByTimeAsync(700);
    expect(ended.readings().camera?.status).toBe('on');
    camera.track.dispatchEvent(new Event('ended'));
    microphone.track.dispatchEvent(new Event('ended'));
    expect(ended.readings().camera?.note).toContain('switched off');
    expect(ended.readings().microphone?.note).toContain('switched off');
    ended.monitor.stop();

    FakeWorker.reading = null;
    const broken = monitorFor({ active_signals: ['browser', 'camera'] });
    void broken.monitor.start();
    await vi.advanceTimersByTimeAsync(700);
    expect(broken.readings().camera?.note).toContain('stopped working');
    broken.monitor.stop();

    FakeWorker.starts = false;
    const unloaded = monitorFor({ active_signals: ['browser', 'camera'] });
    void unloaded.monitor.start();
    await vi.advanceTimersByTimeAsync(700);
    expect(unloaded.readings().camera?.note).toContain('could not be started');
    unloaded.monitor.stop();
  });

  it('learns the normal position again on request', async () => {
    const { monitor, readings } = monitorFor({ active_signals: ['browser', 'camera'] });
    void monitor.start();
    await vi.advanceTimersByTimeAsync(12_000);
    expect(readings().camera?.note).toBe('One face in view.');
    monitor.recalibrateCamera();
    await vi.advanceTimersByTimeAsync(600);
    expect(readings().camera?.note).toContain('Learning');
    monitor.stop();
  });

  it('waits for a click when the browser keeps audio paused', async () => {
    const { monitor, readings } = monitorFor({ active_signals: ['browser', 'microphone'] });
    vi.stubGlobal('AudioContext', class extends FakeAudioContext {
      override state = 'suspended';
      override resume = vi.fn(async () => { if (audioAllowed) this.state = 'running'; });
    });
    let audioAllowed = false;
    void monitor.start();
    await vi.advanceTimersByTimeAsync(500);
    expect(readings().microphone).toMatchObject({ status: 'starting', note: expect.stringContaining('next click') });
    audioAllowed = true;
    document.dispatchEvent(new Event('pointerdown'));
    await vi.advanceTimersByTimeAsync(500);
    expect(readings().microphone?.status).toBe('on');
    monitor.stop();
  });
});

it('refuses a face model that answers a picture with something else', async () => {
  const reader = new FaceReader();
  const reading = reader.read({} as ImageBitmap, 0);
  workers[0]?.onmessage?.({ data: { type: 'ready' } });
  await expect(reading).rejects.toThrow('gave no reading');
});

describe('window sender', () => {
  const measured = { started_at: '', duration_seconds: 15 } as MeasuredWindow;

  it('keeps the order through an outage and skips a refused window', async () => {
    vi.useFakeTimers();
    let down = true;
    const seen: number[] = [];
    const { ApiError } = await import('../src/api/http');
    const sender = new WindowSender(3, async ({ sequence }) => {
      if (down) throw new TypeError('offline');
      if (sequence === 4) throw new ApiError(400, 'INVALID_REQUEST', 'no');
      seen.push(sequence);
    });
    for (let i = 0; i < 3; i += 1) sender.add(measured);
    await vi.advanceTimersByTimeAsync(500);
    expect(seen).toEqual([]);
    down = false;
    window.dispatchEvent(new Event('online'));
    await vi.advanceTimersByTimeAsync(0);
    expect(seen).toEqual([3, 5]);
  });

  it('sends every window it still has when a slow answer comes after the oldest were dropped', async () => {
    vi.useFakeTimers();
    const seen: number[] = [];
    let answer: () => void = () => undefined;
    const sender = new WindowSender(1, ({ sequence }) => {
      seen.push(sequence);
      return sequence === 1 ? new Promise<void>((resolve) => { answer = resolve; }) : Promise.resolve();
    });
    for (let i = 0; i < 250; i += 1) sender.add(measured);
    answer();
    await vi.advanceTimersByTimeAsync(0);
    expect(seen).toEqual([1, ...Array.from({ length: 240 }, (_, index) => index + 11)]);
  });

  it('gives up after one more try once finished, and never grows without end', async () => {
    vi.useFakeTimers();
    const send = vi.fn(async () => { throw new TypeError('offline'); });
    const sender = new WindowSender(1, send);
    for (let i = 0; i < 300; i += 1) sender.add(measured);
    await vi.advanceTimersByTimeAsync(0);
    sender.finish();
    await vi.advanceTimersByTimeAsync(120_000);
    expect(send).toHaveBeenCalledTimes(2);
    expect(send).toHaveBeenLastCalledWith(expect.objectContaining({ sequence: 61 }));
  });
});

describe('consent form', () => {
  const show = () => {
    const onChoose = vi.fn();
    render(<ConsentForm notice={notice} busy={false} action="Start exam" onChoose={onChoose} />);
    return onChoose;
  };

  it('ticks nothing beforehand and gives both buttons the same look', () => {
    show();
    for (const box of screen.getAllByRole('checkbox')) expect(box).not.toBeChecked();
    const [yes, no] = screen.getAllByRole('button', { name: /^Start exam/ });
    expect(yes?.className).toBe(no?.className);
  });

  it.each([[[]], [['Camera']], [['Microphone', 'Typing rhythm']], [['Camera', 'Microphone', 'Typing rhythm']]])(
    'passes on exactly the choices %j', async (names) => {
      const onChoose = show();
      for (const name of names) await userEvent.click(screen.getByRole('checkbox', { name: new RegExp(`^${name}`) }));
      await userEvent.click(screen.getByRole('button', { name: 'Start exam with my choices' }));
      expect(onChoose).toHaveBeenCalledWith({
        camera: names.includes('Camera'), microphone: names.includes('Microphone'), keystrokes: names.includes('Typing rhythm'),
      });
    });

  it('declines everything with the other button, ticked boxes or not', async () => {
    const onChoose = show();
    await userEvent.click(screen.getByRole('checkbox', { name: /^Camera/ }));
    await userEvent.click(screen.getByRole('button', { name: /Start exam without/ }));
    expect(onChoose).toHaveBeenCalledWith(NO_CONSENT);
  });

  it('shows the own camera on request and stops it again', async () => {
    const { unmount } = render(<CameraCheck />);
    await userEvent.click(screen.getByRole('button', { name: 'Check my camera' }));
    expect(screen.getByLabelText('Your own camera picture')).toBeInTheDocument();
    await waitFor(() => expect(getUserMedia).toHaveBeenCalled());
    await act(async () => undefined);
    await userEvent.click(screen.getByRole('button', { name: 'Close camera view' }));
    expect(camera.track.stop).toHaveBeenCalled();
    getUserMedia.mockRejectedValue(new DOMException('', 'NotFoundError'));
    await userEvent.click(screen.getByRole('button', { name: 'Check my camera' }));
    expect(await screen.findByText(/No camera was found/)).toBeInTheDocument();
    unmount();
  });

  it('stops a camera that opens after its view was closed, and does not complain about one refused then', async () => {
    const answers: { open: (stream: MediaStream) => void; refuse: (error: Error) => void }[] = [];
    getUserMedia.mockImplementation(() => new Promise((open, refuse) => { answers.push({ open, refuse }); }));
    render(<CameraCheck />);
    for (let i = 0; i < 2; i += 1) {
      await userEvent.click(screen.getByRole('button', { name: 'Check my camera' }));
      await userEvent.click(screen.getByRole('button', { name: 'Close camera view' }));
    }
    await act(async () => answers[0]?.open(camera.stream));
    expect(camera.track.stop).toHaveBeenCalled();
    await act(async () => answers[1]?.refuse(new DOMException('', 'NotAllowedError')));
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.getByRole('button', { name: 'Check my camera' })).toBeInTheDocument();
  });
});

function Room({ enabled = true, withAnswers = true }: { enabled?: boolean; withAnswers?: boolean }) {
  const answers = useRef<HTMLDivElement>(null);
  const clock = useRef(new ServerClock('2026-12-22T10:00:00Z'));
  const proctoring = useProctoring({ attemptId: 'a-1', enabled, clock: clock.current, answers });
  return <>{withAnswers && <div ref={answers} />}<ProctorPanel proctoring={proctoring} /></>;
}
const row = (name: string) => screen.getByText(name, { selector: '.signal-name' }).closest('li') as HTMLElement;

describe('panel', () => {
  const SESSION = 'GET /v1/attempts/a-1/proctor';
  const CONSENT = '/v1/attempts/a-1/proctor/consent';

  it('says why each signal is on or off', async () => {
    fakeServer({ [SESSION]: sessionWith({ camera: true, microphone: true, active_signals: ['browser', 'microphone'] }) });
    renderAs('student-1', <Room />);
    await waitFor(() => expect(row('Microphone')).toHaveTextContent('On'));
    expect(row('This page')).toHaveTextContent('You have not left this page.');
    expect(row('Camera')).toHaveTextContent('Switched off for you by your instructor.');
    expect(row('Typing rhythm')).toHaveTextContent('You said no to this.');
  });

  it('stops the devices at once on withdrawal, tells the server later, and stays off after a refresh', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const server = fakeServer({ [SESSION]: sessionWith(all()), [`DELETE ${CONSENT}`]: offline });
    const first = renderAs('student-1', <Room />);
    await waitFor(() => expect(row('Camera')).toHaveTextContent('On'));
    fireEvent.click(screen.getByRole('button', { name: 'Stop measuring me' }));
    expect(camera.track.stop).toHaveBeenCalled();
    expect(microphone.track.stop).toHaveBeenCalled();
    expect(await screen.findByText(/Stopped on this device/)).toBeInTheDocument();
    first.unmount();

    getUserMedia.mockClear();
    server.routes[`DELETE ${CONSENT}`] = () => {
      server.routes[SESSION] = sessionWith({ ...all(), withdrawn: true, active_signals: ['browser'] });
      return new Answer(204);
    };
    renderAs('student-1', <Room />);
    await waitFor(() => expect(row('Camera')).toHaveTextContent('You stopped this.'));
    expect(getUserMedia).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: 'Stop measuring me' })).toBeNull();
  });

  it('stops a device that an accommodation switches off during the exam', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fakeServer({
      [SESSION]: sessionWith(all()),
      'POST /v1/attempts/a-1/proctor/windows': new Answer(202, { active_signals: ['browser', 'microphone', 'keystrokes'] }),
    });
    renderAs('student-1', <Room />);
    await waitFor(() => expect(row('Camera')).toHaveTextContent('On'));
    await act(async () => { await vi.advanceTimersByTimeAsync(15_000); });
    await waitFor(() => expect(row('Camera')).toHaveTextContent('Switched off for you by your instructor.'));
    expect(camera.track.stop).toHaveBeenCalled();
    expect(microphone.track.stop).not.toHaveBeenCalled();
    expect(row('Microphone')).toHaveTextContent('On');
  });

  it('asks again when the choice never reached the server', async () => {
    const server = fakeServer({
      'GET /v1/proctoring/notice': notice,
      [`PUT ${CONSENT}`]: refuse(409, 'CONFLICT', 'exam time is over'),
    });
    renderAs('student-1', <Room />);
    await userEvent.click(await screen.findByText(/Nothing is measured yet/));
    await userEvent.click(await screen.findByRole('button', { name: 'Go on with my choices' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Exam time is over.');
    server.routes[`PUT ${CONSENT}`] = sessionWith();
    await userEvent.click(screen.getByRole('button', { name: /Go on without/ }));
    await waitFor(() => expect(row('This page')).toHaveTextContent('On'));
    expect(server.sent(`PUT ${CONSENT}`).at(-1)?.body).toEqual({ notice_version: 'n1', ...NO_CONSENT });
  });

  it('lets go of every device when the page closes or the attempt ends', async () => {
    fakeServer({ [SESSION]: sessionWith(all()), 'POST /v1/attempts/a-1/proctor/windows': new Answer(202) });
    const view = renderAs('student-1', <Room />);
    await waitFor(() => expect(row('Camera')).toHaveTextContent('On'));
    view.unmount();
    expect(camera.track.stop).toHaveBeenCalled();
    expect(microphone.track.stop).toHaveBeenCalled();
  });

  it('starts no device when the page closes before the server answers', async () => {
    let answer: (session: ProctorSession) => void = () => undefined;
    const server = fakeServer({ [SESSION]: () => new Promise((resolve) => { answer = resolve; }) });
    const view = renderAs('student-1', <Room />);
    await waitFor(() => expect(server.sent(SESSION)).toHaveLength(1));
    view.unmount();
    await act(async () => answer(sessionWith(all())));
    expect(getUserMedia).not.toHaveBeenCalled();
  });

  it('starts no device when the page closes while a late choice is being saved', async () => {
    let answer: (session: ProctorSession) => void = () => undefined;
    const server = fakeServer({ 'GET /v1/proctoring/notice': notice, [`PUT ${CONSENT}`]: () => new Promise((resolve) => { answer = resolve; }) });
    const view = renderAs('student-1', <Room />);
    await userEvent.click(await screen.findByText(/Nothing is measured yet/));
    await userEvent.click(await screen.findByRole('button', { name: 'Go on with my choices' }));
    await waitFor(() => expect(server.sent(`PUT ${CONSENT}`)).toHaveLength(1));
    view.unmount();
    await act(async () => answer(sessionWith(all())));
    expect(getUserMedia).not.toHaveBeenCalled();
  });

  it('measures nothing on a page without answers', async () => {
    fakeServer({ [SESSION]: sessionWith(all()) });
    renderAs('student-1', <Room withAnswers={false} />);
    await waitFor(() => expect(row('Camera')).toHaveTextContent('Starting'));
    expect(getUserMedia).not.toHaveBeenCalled();
  });

  it('shows this page as off, without a reason, when the server does not list it', async () => {
    fakeServer({ [SESSION]: sessionWith({ active_signals: [] }) });
    renderAs('student-1', <Room />);
    await waitFor(() => expect(row('This page')).toHaveTextContent(/^This pageOff$/));
  });

  it('never shows a stopped camera as starting when the server refuses to say what it knows', async () => {
    const server = fakeServer({ [SESSION]: sessionWith(all()), [`DELETE ${CONSENT}`]: new Answer(204) });
    renderAs('student-1', <Room />);
    await waitFor(() => expect(row('Camera')).toHaveTextContent('On'));
    server.routes[SESSION] = refuse(403, 'FORBIDDEN', 'not your attempt');
    await userEvent.click(screen.getByRole('button', { name: 'Stop measuring me' }));
    await waitFor(() => expect(server.sent(SESSION)).toHaveLength(2));
    await act(async () => undefined);
    expect(camera.track.stop).toHaveBeenCalled();
    expect(row('Camera')).toHaveTextContent('Off');
    expect(screen.queryByRole('button', { name: 'Stop measuring me' })).toBeNull();
  });

  it('learns the position again when the student sits differently', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fakeServer({ [SESSION]: sessionWith(all()), 'POST /v1/attempts/a-1/proctor/windows': new Answer(202) });
    renderAs('student-1', <Room />);
    await waitFor(() => expect(row('Camera')).toHaveTextContent('Learning your normal position'));
    await act(async () => { await vi.advanceTimersByTimeAsync(12_000); });
    expect(row('Camera')).toHaveTextContent('One face in view.');
    fireEvent.click(screen.getByRole('button', { name: 'I changed how I sit' }));
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(row('Camera')).toHaveTextContent('Learning your normal position');
  });

  it('offers full screen without forcing it', async () => {
    fakeServer({ [SESSION]: sessionWith() });
    Object.defineProperty(document, 'fullscreenEnabled', { configurable: true, value: true });
    const requestFullscreen = vi.fn(async () => { throw new Error('refused'); });
    Object.assign(document.documentElement, { requestFullscreen });
    renderAs('student-1', <Room />);
    await userEvent.click(await screen.findByRole('button', { name: /Use full screen/ }));
    await waitFor(() => expect(screen.queryByRole('button', { name: /Use full screen/ })).toBeNull());
    Object.defineProperty(document, 'fullscreenEnabled', { configurable: true, value: false });
  });
});

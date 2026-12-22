// Author: Animesh Kumar Dubey
import { useEffect, useRef, useState } from 'react';
import { Message } from '../components/Message';
import { CAMERA } from './cameraSensor';
import { mediaProblem, stopTracks } from './sensor';

/** Shows the student their own camera before the exam. The picture stays on this screen. */
export function CameraCheck() {
  const [open, setOpen] = useState(false);
  const [problem, setProblem] = useState('');
  const video = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    if (!open) return;
    let closed = false;
    let stream: MediaStream | undefined;
    const show = async () => {
      try {
        const opened = await navigator.mediaDevices.getUserMedia(CAMERA);
        if (closed) return stopTracks(opened);
        stream = opened;
        if (video.current) video.current.srcObject = opened;
      } catch (error) {
        if (closed) return;
        setProblem(mediaProblem(error, 'camera'));
        setOpen(false);
      }
    };
    void show();
    return () => { closed = true; stopTracks(stream); };
  }, [open]);

  return (
    <div className="camera-check">
      <button type="button" className="button" onClick={() => { setProblem(''); setOpen(!open); }}>
        {open ? 'Close camera view' : 'Check my camera'}
      </button>
      {open && (
        <figure>
          <video ref={video} autoPlay muted playsInline aria-label="Your own camera picture" />
          <figcaption>Only you see this. Sit so your face is lit from the front.</figcaption>
        </figure>
      )}
      <Message tone="warning">{problem}</Message>
    </div>
  );
}

// Author: Animesh Kumar Dubey
import { useState, type ReactNode } from 'react';
import type { AuthSource } from './api/http';
import type { Identity } from './auth/identity';
import { Brand } from './components/Brand';
import { InstructorWorkspace } from './instructor/InstructorWorkspace';
import { goTo } from './lib/useHashRoute';
import { ReviewerWorkspace } from './reviewer/ReviewerWorkspace';
import { SessionProvider } from './session';
import { StudentWorkspace } from './student/StudentWorkspace';

interface Props {
  identity: Identity;
  auth: AuthSource;
  /** Who is signed in, and how to change that. */
  children: ReactNode;
}

/** The page frame. The role decides which workspace shows; the server checks it again on every call. */
export function Workspace({ identity, auth, children }: Props) {
  const [area, setArea] = useState<'exams' | 'reviews'>('exams');
  const { role } = identity;
  const show = (next: typeof area) => { goTo(''); setArea(next); };
  return (
    <SessionProvider identity={identity} auth={auth}>
      <a className="skip-link" href="#main" onClick={(event) => { event.preventDefault(); document.getElementById('main')?.focus(); }}>
        Skip to content
      </a>
      <div className="shell">
        <header className="topbar">
          <Brand />
          {role === 'admin' && (
            <nav className="app-nav" aria-label="Areas">
              <button type="button" aria-pressed={area === 'exams'} onClick={() => show('exams')}>Exams</button>
              <button type="button" aria-pressed={area === 'reviews'} onClick={() => show('reviews')}>Reviews</button>
            </nav>
          )}
          <div className="account">{children}</div>
        </header>
        <main id="main" tabIndex={-1}>
          {role === 'student' && <StudentWorkspace />}
          {(role === 'instructor' || (role === 'admin' && area === 'exams')) && <InstructorWorkspace />}
          {(role === 'reviewer' || (role === 'admin' && area === 'reviews')) && <ReviewerWorkspace />}
        </main>
        <footer>
          <p>Northstar Exam. Signals are never a verdict: people decide, and every decision can be appealed.</p>
        </footer>
      </div>
    </SessionProvider>
  );
}

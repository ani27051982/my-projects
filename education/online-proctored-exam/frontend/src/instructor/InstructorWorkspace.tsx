// Author: Animesh Kumar Dubey
import { useHashRoute } from '../lib/useHashRoute';
import { AccommodationsPage } from './AccommodationsPage';
import { BankEditorPage } from './BankEditorPage';
import { BanksPage } from './BanksPage';
import { ExamEditorPage } from './ExamEditorPage';
import { ExamsPage } from './ExamsPage';
import { MarkingPage } from './MarkingPage';

export function InstructorWorkspace() {
  const [view, id] = useHashRoute();
  if (view === 'new') return <ExamEditorPage key={id} copyOf={id} />;
  if (view === 'banks') return <BanksPage />;
  if (view === 'bank') return <BankEditorPage key={id} bankId={id} />;
  if (view === 'marking' && id) return <MarkingPage key={id} examId={id} />;
  if (view === 'accommodations' && id) return <AccommodationsPage examId={id} />;
  return <ExamsPage />;
}

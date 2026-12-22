// Author: Animesh Kumar Dubey
import { useHashRoute } from '../lib/useHashRoute';
import { AccommodationsPage } from './AccommodationsPage';
import { ExamEditorPage } from './ExamEditorPage';
import { ExamsPage } from './ExamsPage';
import { MarkingPage } from './MarkingPage';

export function InstructorWorkspace() {
  const [view, id] = useHashRoute();
  if (view === 'new') return <ExamEditorPage key={id} copyOf={id} />;
  if (view === 'marking' && id) return <MarkingPage examId={id} />;
  if (view === 'accommodations' && id) return <AccommodationsPage examId={id} />;
  return <ExamsPage />;
}

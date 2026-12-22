import { CircleDashed } from 'lucide-react';

export function ModulePage({ title }: { title: string }) {
  return (
    <section className="module-page" aria-labelledby="page-title">
      <h1 id="page-title">{title}</h1>
      <div className="module-empty">
        <span className="empty-icon"><CircleDashed size={21} aria-hidden="true" /></span>
        <p>Chưa tích hợp</p>
      </div>
    </section>
  );
}

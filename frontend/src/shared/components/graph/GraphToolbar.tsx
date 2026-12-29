import { Button, Select } from 'antd';
import { Expand, Minus, Plus, RotateCcw, Trash2 } from 'lucide-react';
import type { GraphLayout } from './graphTypes';

export function GraphToolbar({ count, relationships, zoom, fit, layout, clear, reload, total, mode, setMode, labels, toggleLabels, viewportControls = true }: {
  count: number; relationships: number; zoom: (factor: number) => void;
  fit: () => void; layout: () => void; clear: () => void; reload?: () => void;
  total?: { nodes: number; relationships: number };
  mode: GraphLayout; setMode: (layout: GraphLayout) => void;
  labels: boolean; toggleLabels: () => void;
  viewportControls?: boolean;
}) {
  return <div className="kg-toolbar">
    <span aria-live="polite">{total ? `Đã tải ${count}/${total.nodes} node · ${relationships}/${total.relationships} cạnh` :
      `${count} node · ${relationships} cạnh`}</span>
    <div className="kg-toolbar-actions">
      <Select size="small" aria-label="Bố trí đồ thị" value={mode} onChange={setMode} virtual={false}
        options={[{ label: 'Entity-centric', value: 'entity' }, { label: 'Thứ tự thời gian', value: 'timeline' }]} />
      <Button size="small" aria-pressed={labels} onClick={toggleLabels}>{labels ? 'Ẩn nhãn' : 'Hiện nhãn'}</Button>
      {viewportControls && <><Button size="small" title="Phóng to" aria-label="Phóng to" icon={<Plus size={15} />} disabled={!count} onClick={() => zoom(1.25)} />
      <Button size="small" title="Thu nhỏ" aria-label="Thu nhỏ" icon={<Minus size={15} />} disabled={!count} onClick={() => zoom(0.8)} />
      <Button size="small" icon={<Expand size={15} />} disabled={!count} onClick={fit}>Fit graph</Button>
      <Button size="small" icon={<RotateCcw size={15} />} disabled={!count} onClick={layout}>Sắp xếp</Button></>}
      {reload ? <Button size="small" onClick={reload}>Tải lại</Button> :
        <Button size="small" icon={<Trash2 size={15} />} disabled={!count} onClick={clear}>Làm trống</Button>}
    </div>
  </div>;
}

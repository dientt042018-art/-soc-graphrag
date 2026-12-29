import { Alert, Button, Input, Modal, Space } from 'antd';
import { useState } from 'react';
import type { useInvestigation } from '../hooks/useInvestigation';

export function InvestigationPanel({ model, node, graphBusy }: {
  model: ReturnType<typeof useInvestigation>; node?: string; graphBusy: boolean;
}) {
  const [library, setLibrary] = useState(false);
  const [confirm, setConfirm] = useState<{ next: () => unknown }>();
  const [deleteOpen, setDeleteOpen] = useState(false);
  const { opened, busy, dirty } = model;
  const visibleNotes = model.notes.filter(note => note.subject === null || note.subject === node);
  function go(next: () => unknown) {
    if (dirty) setConfirm({ next });
    else next();
  }
  function note(subject: string | null) {
    model.setNotes([...model.notes, { id: crypto.randomUUID(), subject, text: '' }]);
  }

  return <section className="kg-investigation">
    <Space wrap>
      <Button disabled={busy} onClick={() => go(model.create)}>Tạo mới</Button>
      <Button disabled={busy} onClick={() => { setLibrary(true); void model.browse(); }}>Mở bản lưu</Button>
      {opened && <Input aria-label="Tên đồ thị" value={model.title} maxLength={120} disabled={busy}
        onChange={e => model.setTitle(e.target.value)} />}
      <Button type="primary" disabled={busy || graphBusy || !dirty || (opened && !model.title.trim())}
        onClick={() => model.save()}>Lưu đồ thị</Button>
      {opened && <Button danger disabled={busy} onClick={() => setDeleteOpen(true)}>Xóa bản lưu</Button>}
      <span role="status">{busy ? 'Đang xử lý…' : model.status}</span>
      {!busy && dirty && <span>Chưa lưu</span>}
      {opened && <span>Revision {opened.revision}</span>}
    </Space>
    {!!opened?.pending.length && <Alert type="warning" title={
      'Tham chiếu chưa hiển thị · ' + Object.entries(opened.coverage).map(([k,v]) =>
        ({ resolved: 'đã xác minh', stale: 'pin cũ', unavailable: 'không khả dụng', unchecked: 'chưa kiểm' }[k] ?? k) + ' ' + v).join(' · ')
    } description={<details><summary>Quản lý tham chiếu</summary>
      {opened.pending.map((item, i) => <div key={item.id}>
        Tham chiếu {i + 1} · {item.status}
        <Button size="small" disabled={busy || model.removed.includes(item.id)} onClick={() => model.remove(item.id)}>
          Loại khỏi bản lưu
        </Button>
      </div>)}
      <Button disabled={busy} onClick={() => go(() => model.open(opened.id))}>Thử mở lại</Button>
    </details>} />}
    {!!opened?.missing_links && <p>{opened.missing_links} liên kết đang chờ xác minh.</p>}
    {opened && <details>
      <summary>Ghi chú điều tra</summary>
      <Space>
        <Button size="small" disabled={busy || model.notes.length >= 100} onClick={() => note(null)}>Ghi chú đồ thị</Button>
        {node && <Button size="small" disabled={busy || model.notes.length >= 100} onClick={() => note(node)}>Ghi chú node</Button>}
      </Space>
      {visibleNotes.map(n => <div key={n.id}>
        <Input.TextArea aria-label={n.subject ? 'Nội dung ghi chú node' : 'Nội dung ghi chú đồ thị'}
          value={n.text} maxLength={4000} disabled={busy} onChange={e => model.setNotes(
            model.notes.map(old => old.id === n.id ? { ...old, text: e.target.value } : old))} />
        <Button danger size="small" disabled={busy} onClick={() => model.setNotes(model.notes.filter(old => old.id !== n.id))}>
          Xóa ghi chú
        </Button>
      </div>)}
    </details>}
    <Modal open={library} title="Mở đồ thị điều tra" footer={null} onCancel={() => setLibrary(false)}>
      {model.list.map(item => <p key={item.id}><Button disabled={busy} onClick={() => {
        setLibrary(false);
        go(() => model.open(item.id));
      }}>{item.title} · r{item.revision}</Button></p>)}
      {!busy && !model.list.length && <p>Trang này trống.</p>}
      <Space>
        <Button disabled={busy || model.offset === 0} onClick={() => model.browse(model.offset - 50)}>Trang trước</Button>
        <Button disabled={busy || model.list.length < 50} onClick={() => model.browse(model.offset + 50)}>Trang sau</Button>
      </Space>
    </Modal>
    <Modal open={Boolean(confirm)} title="Đồ thị có thay đổi chưa lưu" onCancel={() => setConfirm(undefined)}
      footer={<Space>
        <Button disabled={busy} onClick={() => setConfirm(undefined)}>Ở lại</Button>
        <Button disabled={busy} onClick={() => { setConfirm(undefined); confirm?.next(); }}>Bỏ thay đổi</Button>
        <Button type="primary" disabled={busy || graphBusy} onClick={async () => {
          if (await model.save()) { setConfirm(undefined); confirm?.next(); }
        }}>Lưu và chuyển</Button>
      </Space>} />
    <Modal open={deleteOpen} title="Xóa đồ thị điều tra?" onCancel={() => setDeleteOpen(false)}
      okText="Xóa" okButtonProps={{ danger: true, disabled: busy }} onOk={() => {
        setDeleteOpen(false);
        void model.destroy();
      }}>
      Bản lưu và ghi chú của đồ thị này sẽ bị xóa.
    </Modal>
  </section>;
}

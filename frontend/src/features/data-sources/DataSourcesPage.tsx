import { useAuth } from '../auth/context';
import { Alert, Button, Card, Empty, Modal, Skeleton } from 'antd';
import { Plus } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { SourceDetails } from './components/SourceDetails';
import { SourceFilters } from './components/SourceFilters';
import { SourceForm } from './components/SourceForm';
import { SourceTable } from './components/SourceTable';
import { disableSource, listClients, listEnvironments, listSources, registerSource, renameSource, writeError } from './data-sources.api';
import type { Client, Environment, Registration, RegistryStatus, Source } from './data-sources.types';
import './data-sources.css';

type Dialog = { kind: 'add' } | { kind: 'edit' | 'disable' | 'view'; source: Source };
type Directory = { key: string; sources: Source[]; clients: Client[]; error?: string; clientError?: string };

export function DataSourcesPage() {
  const canManage = useAuth().user?.role === 'admin';
  const [environments, setEnvironments] = useState<Environment[]>();
  const [environmentError, setEnvironmentError] = useState('');
  const [selectedId, selectId] = useState('');
  const [search, setSearch] = useState('');
  const [status, setStatus] = useState<RegistryStatus | 'ALL'>('ALL');
  const [page, setPage] = useState(1);
  const [environmentRevision, refreshEnvironments] = useState(0);
  const [revision, refreshSources] = useState(0);
  const [directory, setDirectory] = useState<Directory>();
  const [dialog, setDialog] = useState<Dialog>();
  const [submitting, setSubmitting] = useState(false);
  const writePending = useRef(false);
  const [failure, setFailure] = useState('');
  const [notice, setNotice] = useState('');

  const environment = environments?.find(row => row.environment_id === selectedId) ??
    environments?.find(row => row.status === 'ACTIVE') ?? environments?.[0];
  const id = environment?.environment_id ?? '';
  const key = `${id}:${revision}`;
  const current = directory?.key === key ? directory : undefined;
  const activeClients = current?.clients.filter(row => row.status === 'ACTIVE') ?? [];

  useEffect(() => {
    const request = new AbortController();
    listEnvironments(request.signal).then(rows => {
      if (!request.signal.aborted) setEnvironments(rows);
    }).catch(() => {
      if (!request.signal.aborted) setEnvironmentError('Không thể tải danh sách Environment.');
    });
    return () => request.abort();
  }, [environmentRevision]);

  useEffect(() => {
    if (!id) return;
    const request = new AbortController();
    Promise.allSettled([listSources(id, request.signal), listClients(id, request.signal)]).then(([sources, clients]) => {
      if (request.signal.aborted) return;
      setDirectory({
        key,
        sources: sources.status === 'fulfilled' ? sources.value : [],
        clients: clients.status === 'fulfilled' ? clients.value : [],
        error: sources.status === 'rejected' ? 'Không thể tải nguồn của Environment này.' : undefined,
        clientError: clients.status === 'rejected' ? 'Không thể tải Client. Chưa thể đăng ký nguồn.' : undefined,
      });
    });
    return () => request.abort();
  }, [id, key]);

  function chooseEnvironment(next: string) {
    selectId(next);
    setDialog(undefined);
    setNotice('');
    setPage(1);
    refreshSources(value => value + 1);
  }

  function refresh() {
    setPage(1);
    setNotice('');
    setEnvironmentError('');
    setEnvironments(undefined);
    refreshEnvironments(value => value + 1);
    refreshSources(value => value + 1);
  }

  function open(next: Dialog) {
    setFailure('');
    setDialog(next);
  }

  function close() {
    if (!writePending.current) setDialog(undefined);
  }

  async function submit(values?: Registration) {
    if (writePending.current || !dialog || dialog.kind === 'view') return;
    writePending.current = true;
    setSubmitting(true);
    setFailure('');
    setNotice('');
    try {
      if (dialog.kind === 'disable') {
        await disableSource(dialog.source.source_id);
        setNotice('Đã vô hiệu hóa nguồn.');
      } else if (dialog.kind === 'edit' && values) {
        await renameSource(dialog.source.source_id, values.name);
        setNotice('Đã lưu thay đổi.');
      } else if (dialog.kind === 'add' && values) {
        await registerSource(id, values);
        setNotice('Đã đăng ký nguồn và tạo binding.');
      }
      setDialog(undefined);
      setPage(1);
      refreshSources(value => value + 1);
    } catch (error) {
      setFailure(writeError(error));
    } finally {
      writePending.current = false;
      setSubmitting(false);
    }
  }

  const query = search.trim().toLocaleLowerCase();
  const rows = current?.sources.filter(row =>
    (status === 'ALL' || row.status === status) &&
    [row.name, row.producer_hint, row.source_type_hint].some(value => value?.toLocaleLowerCase().includes(query)),
  ).sort((left, right) => left.name.localeCompare(right.name)) ?? [];

  return <section className="sources-page" aria-labelledby="sources-title">
    <header className="sources-heading">
      <div><h1 id="sources-title">Data Sources</h1>
        <p className="source-muted">Trạng thái đăng ký nguồn trong từng Environment.</p>
      </div>
      {canManage && <Button type="primary" icon={<Plus size={17} />} onClick={() => open({ kind: 'add' })}
        disabled={environment?.status !== 'ACTIVE' || !activeClients.length || Boolean(current?.error)}>Add Source</Button>}
    </header>
    <Card size="small">
      <SourceFilters environments={environments ?? []} environment={id} selectEnvironment={chooseEnvironment}
        search={search} setSearch={value => { setSearch(value); setPage(1); }}
        status={status} setStatus={value => { setStatus(value); setPage(1); }}
        refresh={refresh} disabled={submitting} />
    </Card>
    {notice && <Alert type="success" showIcon title={notice} closable onClose={() => setNotice('')} />}
    {environmentError && <Alert type="error" showIcon title={environmentError} />}
    {current?.error && <Alert type="error" showIcon title={current.error} />}
    {current?.clientError && <Alert type="warning" showIcon title={current.clientError} />}
    {current && !current.error && !current.clientError && environment?.status === 'ACTIVE' && !activeClients.length &&
      <Alert type="info" showIcon title="Cần một Client đang Active để đăng ký nguồn." />}
    <Card size="small" aria-busy={(!environments && !environmentError) || Boolean(id && !current)}>
      {!environments && !environmentError && <div role="status" aria-label="Đang tải Environment"><Skeleton active /></div>}
      {environments?.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="Chưa có Environment." />}
      {id && !current?.error && <SourceTable rows={rows} loading={!current} page={page} setPage={setPage}
        empty={query || status !== 'ALL' ? 'Không tìm thấy nguồn phù hợp.' : 'Environment này chưa có nguồn.'}
        view={source => open({ kind: 'view', source })} edit={canManage ? source => open({ kind: 'edit', source }) : undefined}
        disable={canManage ? source => open({ kind: 'disable', source }) : undefined} />}
    </Card>
    {dialog?.kind === 'view' && <SourceDetails key={dialog.source.source_id} id={dialog.source.source_id}
      environment={environment?.name ?? id} clients={current?.clients ?? []} close={close} />}
    {(dialog?.kind === 'add' || dialog?.kind === 'edit') && <SourceForm clients={activeClients}
      source={dialog.kind === 'edit' ? dialog.source : undefined} submitting={submitting}
      error={failure} cancel={close} submit={submit} />}
    {dialog?.kind === 'disable' && <Modal open title={`Vô hiệu hóa ${dialog.source.name}?`}
      okText="Vô hiệu hóa" cancelText="Hủy" okButtonProps={{ danger: true }}
      cancelButtonProps={{ disabled: submitting }} closable={!submitting} mask={{ closable: !submitting }}
      keyboard={!submitting} confirmLoading={submitting} onOk={() => void submit()} onCancel={close}>
      <p>Acquisition sẽ từ chối log mới từ nguồn này. Dữ liệu lịch sử và binding vẫn được lưu giữ.</p>
      {failure && <Alert type="error" showIcon title={failure} />}
    </Modal>}
  </section>;
}

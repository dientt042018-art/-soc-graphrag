import { Alert, Button, Card, Empty, Skeleton } from 'antd';
import { useState } from 'react';
import { AdvancedFilters } from './components/AdvancedFilters';
import { EvidenceWorkspace } from './components/EvidenceWorkspace';
import { GraphRAGContextBar } from './components/GraphRAGContextBar';
import { QuestionComposer } from './components/QuestionComposer';
import { ResponsePanel } from './components/ResponsePanel';
import { useGraphRAG } from './hooks/useGraphRAG';
import type { EvidenceRef, Filters, Mode } from './types/graphragTypes';
import './graphrag.css';

const emptyFilters: Filters = { source_ids: [] };

export default function GraphRAGPage() {
  const model = useGraphRAG();
  const [mode, setMode] = useState<Mode>('QUERY');
  const [question, setQuestion] = useState('');
  const [submitted, setSubmitted] = useState('');
  const [approved, setApproved] = useState(false);
  const [environmentId, setEnvironmentId] = useState('');
  const [filters, setFilters] = useState<Filters>(emptyFilters);
  const [picked, setPicked] = useState<EvidenceRef | null>(null);
  const [tab, setTab] = useState('graph');
  const [collapsed, setCollapsed] = useState(false);
  const { workspace, result } = model;
  const environment = workspace?.environments.find(row => row.id === environmentId) ??
    (workspace?.environments.length === 1 ? workspace.environments[0] : undefined);
  const resultEnvironment = workspace?.environments.find(row => row.id === result?.context?.environment_id);

  return <section className="rag-page" aria-labelledby="rag-title">
    <h1 id="rag-title">GraphRAG Workspace</h1>
    {!workspace && (model.loadError ?
      <Alert type="error" showIcon title={model.loadError}
        action={<Button size="small" onClick={model.retry}>Thử lại</Button>} /> :
      <Card size="small"><Skeleton active aria-label="Đang tải context GraphRAG" /></Card>)}
    {workspace && <GraphRAGContextBar workspace={workspace} environment={environment?.id ?? ''} mode={mode}
      selectMode={setMode} selectEnvironment={id => { setEnvironmentId(id); setFilters(emptyFilters); }}
      busy={model.busy} advanced={Boolean(filters.source_ids.length || filters.scope || filters.time)}
      filters={environment && <AdvancedFilters key={environment.id} environment={environment} applied={filters}
        apply={setFilters} disabled={model.busy} />} />}
    <div className="rag-layout">
      <div className="rag-column">
        {model.error && <Alert type="error" showIcon title={model.error} />}
        {model.busy && <Card size="small"><Skeleton active aria-label="Đang xử lý yêu cầu GraphRAG" /></Card>}
        {result && <Card className="rag-result-card" size="small">
          <p className="rag-muted">{submitted}</p>
          {result.context && <p className="rag-muted">
            {resultEnvironment?.name ?? result.context.environment_id}
            {result.context.selected_source_id && ' · ' + (resultEnvironment?.sources.find(
              source => source.id === result.context?.selected_source_id)?.name ?? result.context.selected_source_id)}
            {result.context.selected_scope && ' · ' + result.context.selected_scope.split(':').slice(-2).join(' · ')}
          </p>}
          <ResponsePanel result={result} select={ref => {
            setPicked(ref);
            setCollapsed(false);
            setTab('list');
          }} />
        </Card>}
        <Card size="small">
          <QuestionComposer question={question} onChange={setQuestion} busy={model.busy} approved={approved}
            allowed={Boolean(workspace?.provider.cloud_allowed && workspace.provider.configured && environment)}
            setApproved={setApproved} submit={() => {
              if (!environment) return;
              setPicked(null);
              setTab('graph');
              setCollapsed(false);
              setSubmitted(question);
              void model.submit(question, mode, environment.id, filters, approved);
              setApproved(false);
            }} />
        </Card>
      </div>
      {result && resultEnvironment ? <EvidenceWorkspace result={result} environment={resultEnvironment}
        picked={picked} select={setPicked} tab={tab} setTab={setTab} collapsed={collapsed} setCollapsed={setCollapsed} /> :
        <Card title="Evidence Workspace" size="small"><Empty image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="Bằng chứng sẽ xuất hiện sau khi có kết quả truy xuất." /></Card>}
    </div>
  </section>;
}

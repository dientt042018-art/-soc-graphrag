import type { WorkspaceResult } from '../types/graphragTypes';

const metrics: Record<string, string> = {
  latency_ms: 'Tổng thời gian (ms)', llm_calls: 'Lượt LLM', gemini_calls: 'Lượt Gemini', retrieval_tool_calls: 'Lượt truy xuất',
  input_tokens: 'Token đầu vào', output_tokens: 'Token đầu ra', total_tokens: 'Tổng token',
  interpretation_latency_ms: 'Hiểu câu hỏi (ms)', response_latency_ms: 'Sinh phản hồi (ms)',
};

export function ExecutionDetails({ result }: { result: WorkspaceResult }) {
  return <div className="rag-execution">
    <h3>Thực thi</h3>
    <dl>{Object.entries(result.metrics).filter(([, value]) => value !== null).map(([name, value]) =>
      <div key={name}><dt>{metrics[name] ?? name}</dt><dd>{value}</dd></div>)}</dl>
    {result.playbook && <p>Playbook · {result.playbook}</p>}
    <h3>Objective</h3>
    <ul>{result.interpretation?.objectives.map(row => <li key={row.objective_id}>{row.goal} · {row.expected_output}</li>)}</ul>
    {result.stages.map(stage => <details key={stage.number} open>
      <summary>Stage {stage.number} · {stage.status ?? stage.plan?.contract_version ?? '—'}</summary>
      <ul>{stage.plan?.steps.map(step => {
        const executed = stage.steps.find(row => row.step_id === step.step_id);
        return <li key={step.step_id}>{step.operation} · {executed?.status ?? 'Chưa chạy'}
          {executed && ' · ' + executed.tool_calls + ' lượt'}
          {!!step.depends_on.length && ' · Sau ' + step.depends_on.join(', ')}</li>;
      })}</ul>
      {!!stage.diagnostics.length && <ul>{stage.diagnostics.map(value => <li key={value}>{value}</li>)}</ul>}
    </details>)}
    <h3>Coverage</h3>
    <ul>{result.response?.coverage.map(row => <li key={row.stage + ':' + row.objective_id}>
      Stage {row.stage} · {row.objective_id} · {row.status}
    </li>)}</ul>
    {!!result.diagnostics.length && <details><summary>Diagnostics</summary><ul>
      {result.diagnostics.map(value => <li key={value}><code>{value}</code></li>)}
    </ul></details>}
  </div>;
}

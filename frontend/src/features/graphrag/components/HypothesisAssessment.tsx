import { Tag } from 'antd';
import { refKey, type Assessment, type EvidenceRef } from '../types/graphragTypes';

const labels: Record<Assessment['status'], string> = {
  SUPPORTED: 'Có căn cứ hỗ trợ',
  PARTIALLY_SUPPORTED: 'Hỗ trợ một phần',
  CONTRADICTED: 'Có bằng chứng mâu thuẫn',
  INSUFFICIENT_EVIDENCE: 'Không đủ bằng chứng',
};

export function HypothesisAssessment({ assessments, select }: {
  assessments: Assessment[]; select: (reference: EvidenceRef) => void;
}) {
  if (!assessments.length) return null;
  return <section className="rag-section"><h3>Đánh giá giả thuyết</h3>
    <p className="rag-muted">Đánh giá theo bằng chứng và điều kiện truy xuất của lượt này.</p>
    {assessments.map(item => <details key={item.hypothesis_id} className="rag-assessment">
      <summary>{item.hypothesis_id} · <Tag title={item.status}>{labels[item.status]}</Tag></summary>
      <p>{item.retrieval_coverage} · {item.activation_reason}</p>
      <ul>{item.conditions.map((condition, index) => <li key={index}>
        {condition.met === null ? 'Chưa xác định' : condition.met ? 'Đã đáp ứng' : 'Chưa đáp ứng'} · {condition.requirement}
      </li>)}</ul>
      {!!item.supporting_evidence.length && <div className="rag-actions">
        {item.supporting_evidence.map(ref => <button className="rag-citation" key={refKey(ref)} type="button"
          onClick={() => select(ref)}>Stage {ref.stage} · {ref.kind} · {ref.key.slice(0, 12)}</button>)}
      </div>}
      {!!item.contradicting_evidence.length && <div className="rag-actions">
        {item.contradicting_evidence.map(ref => <button className="rag-citation" key={refKey(ref)} type="button"
          onClick={() => select(ref)}>Mâu thuẫn · Stage {ref.stage} · {ref.kind} · {ref.key.slice(0, 12)}</button>)}
      </div>}
      {!!item.missing_evidence.length && <><h4>Bằng chứng còn thiếu</h4><ul>
        {item.missing_evidence.map(value => <li key={value}>{value}</li>)}
      </ul></>}
      {!!item.limitations.length && <ul>{item.limitations.map(value => <li key={value}>{value}</li>)}</ul>}
    </details>)}
  </section>;
}

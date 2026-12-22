import { Descriptions } from 'antd';
import type { EventProperties } from '../../api/explorer.api';

const labels = new Map([
  ['alert', 'Security Alert'], ['dns', 'DNS'], ['flow', 'Network Flow'],
  ['http_request', 'HTTP Request'], ['ssh_login_accepted', 'SSH Login Success'],
  ['user_acct', 'User Account'], ['user_auth', 'User Authentication'], ['user_start', 'User Session Start'],
]);

export function eventTypeLabel(type: string) {
  return labels.get(type) ?? type;
}

export function eventTime(event: EventProperties) {
  return event.record_time_ms === undefined ? '—' : new Date(event.record_time_ms).toLocaleString('vi-VN');
}

export function eventTimeKind(kind: string) {
  if (kind === 'activity_reported') return 'Thời gian do nguồn ghi nhận';
  if (kind === 'unknown') return 'Chưa rõ thời gian';
  return kind;
}

export function scopeLabel(status: string) {
  if (status === 'VERIFIED_REPLAY_SCOPE') return 'Scope đã xác minh';
  if (status === 'MISSING_SCOPE') return 'Thiếu scope';
  if (status === 'REJECTED_SCOPE') return 'Scope bị từ chối';
  return status;
}

const commonAudit = [
  ['account_label', 'Tài khoản'], ['activity_name', 'Hoạt động'], ['audit_type', 'Loại Audit'],
  ['audit_operation', 'Thao tác'], ['status_id', 'Trạng thái'], ['audit_observed_hostname', 'Host'],
];
const fields: Record<string, string[][]> = {
  http_request: [['http_method', 'Method'], ['request_target', 'Request target'],
    ['request_path', 'Path'], ['response_code', 'HTTP status']],
  flow: [['src_ip', 'IP nguồn'], ['src_port', 'Cổng nguồn'], ['dst_ip', 'IP đích'],
    ['dst_port', 'Cổng đích'], ['native_protocol', 'Giao thức'], ['protocol_num', 'Protocol ID']],
  dns: [['dns_query_name', 'Domain'], ['dns_query_type', 'Loại truy vấn'], ['rcode', 'Kết quả'],
    ['rcode_id', 'Mã kết quả']],
  alert: [['finding_title', 'Signature'], ['severity_id', 'Severity']],
  ssh_login_accepted: [['account_label', 'Tài khoản'], ['src_ip', 'IP nguồn'],
    ['observed_hostname', 'Host quan sát'], ['auth_method', 'Phương thức']],
  user_acct: commonAudit, user_auth: commonAudit, user_start: commonAudit,
};

export function eventFacts(event: EventProperties) {
  return (fields[event.source_event_type] ?? []).flatMap(([key, label]) => {
    const value = event[key ?? ''];
    return key && label && (typeof value === 'number' || (typeof value === 'string' && value !== ''))
      ? [{ key, label, children: value }] : [];
  });
}

export function EventOverview({ event, sourceName, environmentName }: {
  event: EventProperties; sourceName: string; environmentName: string;
}) {
  const facts = eventFacts(event);
  const heading = event.source_event_type === 'ssh_login_accepted' ? 'Chi tiết xác thực' : 'Chi tiết sự kiện';
  return <>
    <section className="evidence-surface">
      <h3>{heading}</h3>
      {facts.length ? <dl className="evidence-facts">{facts.map(fact => <div key={fact.key}>
        <dt>{fact.label}</dt>
        <dd>{fact.children}</dd>
      </div>)}</dl> : <p className="evidence-muted">Không có thuộc tính nghiệp vụ trong kết quả.</p>}
    </section>
    <section className="evidence-surface">
      <h3>Nguồn dữ liệu</h3>
      <div>{sourceName}</div>
      <div className="evidence-muted">{environmentName}</div>
    </section>
    <details className="evidence-details">
      <summary>Chi tiết kỹ thuật</summary>
      <Descriptions column={1} size="small" items={[
        { key: 'id', label: 'Event ID', children: <code>{event.record_id}</code> },
        { key: 'time', label: 'Time kind', children: <code>{event.time_kind}</code> },
        { key: 'type', label: 'Event type', children: <code>{event.source_event_type}</code> },
        { key: 'class', label: 'Class UID', children: event.class_uid },
        { key: 'source', label: 'Source ID', children: <code>{event.source_id}</code> },
        { key: 'status', label: 'Status ID', children: event.status_id ?? '—' },
      ]} />
    </details>
  </>;
}

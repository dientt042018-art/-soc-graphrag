import { Button, Popover, Table, Tag } from 'antd';
import type { TableColumnsType } from 'antd';
import type { EventNode } from '../../../shared/api/explorer.api';
import { eventFacts, eventTime, eventTimeKind, eventTypeLabel, scopeLabel } from '../../../shared/components/evidence/EventOverview';

export function EventTable({ events, names, open }: {
  events: EventNode[]; names: ReadonlyMap<string, string>; open: (event: EventNode, trigger: HTMLElement) => void;
}) {
  const columns: TableColumnsType<EventNode> = [
    { title: 'Event time', width: '17%', render: (_, { props }) => <>
      <div>{eventTime(props)}</div><span className="event-time-kind" title={props.time_kind}>{eventTimeKind(props.time_kind)}</span>
    </> },
    { title: 'Event type', width: '16%', render: (_, event) =>
      <Button type="link" className="event-open" onClick={click => open(event, click.currentTarget)}>
        {eventTypeLabel(event.props.source_event_type)}
      </Button> },
    { title: 'Data source', width: '17%', render: (_, { props }) => names.get(props.source_id) ?? props.source_id },
    { title: 'Summary', render: (_, { props }) => {
      const summary = eventFacts(props).map(fact => `${fact.label}: ${fact.children}`).join(' · ');
      return summary ? <Popover trigger={['hover', 'focus']} content={<div className="event-summary-full">{summary}</div>}>
        <button type="button" className="event-summary" aria-label={summary}>{summary}</button>
      </Popover> : '—';
    } },
    { title: 'Scope status', width: '14%', render: (_, { props }) =>
      <Tag title={props.scope_status} color={props.scope_status === 'VERIFIED_REPLAY_SCOPE' ? 'cyan' : undefined}>
        {scopeLabel(props.scope_status)}
      </Tag> },
  ];
  return <Table size="small" columns={columns} dataSource={events} pagination={false}
    rowKey={event => event.props.record_id} tableLayout="fixed"
    locale={{ emptyText: 'Không có sự kiện đã lập graph khớp bộ lọc.' }} />;
}

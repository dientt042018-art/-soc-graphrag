import { Button, Table } from 'antd';
import type { TableColumnsType } from 'antd';
import type { EventNode } from '../../api/explorer.api';
import { eventTime, eventTimeKind } from './EventOverview';

export function EventTable({ events, open }: {
  events: EventNode[]; open: (event: EventNode, trigger: HTMLElement) => void;
}) {
  const columns: TableColumnsType<EventNode> = [
    { title: 'Event Time', width: '58%', render: (_, { props }) => <>
      <div>{eventTime(props)}</div><span className="event-time-kind" title={props.time_kind}>{eventTimeKind(props.time_kind)}</span>
    </> },
    { title: 'Chi tiết', render: (_, event) =>
      <Button type="link" onClick={click => open(event, click.currentTarget)}>Xem chi tiết</Button>,
    },
  ];
  return <Table size="small" columns={columns} dataSource={events} pagination={false}
    rowKey={event => event.props.record_id} tableLayout="fixed"
    locale={{ emptyText: 'Không có sự kiện đã lập graph khớp bộ lọc.' }} />;
}

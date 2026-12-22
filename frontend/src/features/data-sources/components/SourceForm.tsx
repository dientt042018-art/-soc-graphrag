import { Alert, Form, Input, Modal, Select } from 'antd';
import type { Client, Registration, Source } from '../data-sources.types';

const producers = [
  { value: 'apache_access', label: 'Apache Access' },
  { value: 'ansible', label: 'Ansible' },
  { value: 'linux_audit', label: 'Linux Audit' },
  { value: 'openssh', label: 'OpenSSH' },
  { value: 'suricata', label: 'Suricata' },
];

export function SourceForm({ source, clients, submitting, error, cancel, submit }: {
  source?: Source;
  clients: Client[];
  submitting: boolean;
  error: string;
  cancel: () => void;
  submit: (values: Registration) => void;
}) {
  const [form] = Form.useForm<Registration>();
  return <Modal open title={source ? 'Chỉnh sửa nguồn' : 'Đăng ký nguồn'}
    okText={source ? 'Lưu thay đổi' : 'Đăng ký'} cancelText="Hủy"
    onOk={() => form.submit()} onCancel={cancel} confirmLoading={submitting}
    cancelButtonProps={{ disabled: submitting }} closable={!submitting}
    mask={{ closable: !submitting }} keyboard={!submitting}>
    {error && <Alert showIcon type="error" title={error} className="source-form-alert" />}
    {!source && <p className="source-muted">Hint mô tả nguồn. Producer approval và verified scope được xác minh riêng.</p>}
    <Form form={form} layout="vertical" disabled={submitting}
      initialValues={{ name: source?.name }} onFinish={values => submit({
        ...values, name: values.name.trim(),
        source_type_hint: values.source_type_hint?.trim() || undefined,
        external_source_id: values.external_source_id?.trim(),
      })}>
      <Form.Item name="name" label="Source Name"
        rules={[{ required: true, whitespace: true, message: 'Nhập tên nguồn.' }]}>
        <Input autoFocus maxLength={128} />
      </Form.Item>
      {source ? <>
        <Form.Item label="Source ID"><Input value={source.source_id} readOnly /></Form.Item>
        <Form.Item label="Producer Hint"><Input value={source.producer_hint ?? '—'} readOnly /></Form.Item>
        <Form.Item label="Source Type Hint"><Input value={source.source_type_hint ?? '—'} readOnly /></Form.Item>
      </> : <>
        <Form.Item name="producer_hint" label="Producer Hint">
          <Select allowClear options={producers} placeholder="Không chọn hint" />
        </Form.Item>
        <Form.Item name="source_type_hint" label="Source Type Hint">
          <Input maxLength={128} placeholder="Ví dụ network-flow" />
        </Form.Item>
        <Form.Item name="client_id" label="Client" rules={[{ required: true, message: 'Chọn Client.' }]}>
          <Select options={clients.map(row => ({ value: row.client_id, label: `${row.name} · ${row.client_type}` }))} />
        </Form.Item>
        <Form.Item name="external_source_id" label="External Source ID"
          rules={[{ required: true, whitespace: true, message: 'Nhập định danh nguồn do Client gửi.' }]}>
          <Input maxLength={128} />
        </Form.Item>
      </>}
    </Form>
  </Modal>;
}

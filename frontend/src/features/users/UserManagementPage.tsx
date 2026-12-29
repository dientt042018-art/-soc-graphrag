import { Alert, Button, Card, Form, Input, Select, Space, Table } from 'antd';
import { useEffect, useState } from 'react';
import { ApiError, requestJson } from '../../shared/api/client';
import { me, passwordMaxLength, passwordMinLength, type Role, type User } from '../auth/authApi';
import { useAuth } from '../auth/context';

type Account = User & { active: boolean };
type Create = { username: string; password: string; role: Role };
const roles = [{ value: 'admin', label: 'Admin' }, { value: 'soc_analyst', label: 'SOC Analyst' }];
const path = '/api/v1/users';
const passwordHint = `Mật khẩu phải có từ ${passwordMinLength} đến ${passwordMaxLength} ký tự.`;

export function UserManagementPage() {
  const { user } = useAuth();
  const [form] = Form.useForm<Create>();
  const [users, setUsers] = useState<Account[]>([]);
  const [offset, setOffset] = useState(0);
  const [refresh, setRefresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    requestJson<Account[]>(`${path}?offset=${offset}`,{signal:controller.signal,cache:'no-store'})
      .then(setUsers).catch(() => { if (!controller.signal.aborted) setError('Không tải được tài khoản.'); });
    return () => controller.abort();
  }, [offset, refresh]);

  async function change(id: string | null, body: Create | Partial<Pick<Account,'role'|'active'>>) {
    setError('');
    setBusy(true);
    try {
      await requestJson(id ? `${path}/${id}` : path, { method:id ? 'PATCH' : 'POST',body });
      if (!id) form.resetFields();
      if (id === user?.id) await me();
      setRefresh(value => value+1);
    } catch (err) {
      const detail = err instanceof ApiError && err.body && typeof err.body === 'object' && 'detail' in err.body
        ? err.body.detail : null;
      setError(detail === 'LAST_ACTIVE_ADMIN' ? 'Cần giữ ít nhất một Admin đang hoạt động.'
        : detail === 'USERNAME_IN_USE' ? 'Tên đăng nhập đã được dùng.'
        : detail === 'PASSWORD_LENGTH' ? passwordHint
        : detail === 'INVALID_USERNAME' ? 'Dùng 3–64 ký tự gồm chữ thường, số, dấu chấm, gạch dưới hoặc gạch ngang.'
        : 'Chưa cập nhật được tài khoản.');
    } finally { setBusy(false); }
  }

  return <section>
    <h1>Quản lý tài khoản</h1>
    {error && <Alert type="error" title={error} />}
    <Card size="small" title="Tạo tài khoản">
      <Form form={form} layout="inline" initialValues={{role:'soc_analyst'}} onFinish={values => void change(null,values)}>
        <Form.Item name="username" label="Tên đăng nhập" rules={[{required:true,min:3,max:64}]}>
          <Input autoComplete="off" maxLength={64} />
        </Form.Item>
        <Form.Item name="password" label="Mật khẩu ban đầu" extra={passwordHint} rules={[
          { required: true, message: 'Nhập mật khẩu ban đầu.' },
          { validator: async (_, password: string | undefined) => {
            const length = password ? [...password].length : 0;
            if (length && (length < passwordMinLength || length > passwordMaxLength)) {
              throw new Error(passwordHint);
            }
          } },
        ]}>
          <Input.Password autoComplete="new-password" />
        </Form.Item>
        <Form.Item name="role" label="Vai trò"><Select options={roles} /></Form.Item>
        <Button type="primary" htmlType="submit" loading={busy}>Tạo tài khoản</Button>
      </Form>
    </Card>
    <Table<Account> rowKey="id" dataSource={users} pagination={false} loading={busy} columns={[
      { title:'Tên đăng nhập',dataIndex:'username' },
      { title:'Vai trò',render:(_,account) => <Select aria-label={`Vai trò của ${account.username}`}
        options={roles} value={account.role} disabled={busy}
        onChange={role => void change(account.id,{role})} /> },
      { title:'Trạng thái',render:(_,account) => account.active ? 'Đang hoạt động' : 'Đã khóa' },
      { title:'Thao tác',render:(_,account) => <Button disabled={busy} onClick={() =>
        void change(account.id,{active:!account.active})}>{account.active ? 'Khóa tài khoản' : 'Mở khóa'}</Button> },
    ]} />
    <Space>
      <Button disabled={!offset || busy} onClick={() => setOffset(offset-50)}>Trang trước</Button>
      <Button disabled={users.length < 50 || busy} onClick={() => setOffset(offset+50)}>Trang sau</Button>
    </Space>
  </section>;
}

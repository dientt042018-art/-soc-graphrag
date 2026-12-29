import { Alert, Button, Card, Form, Input } from 'antd';
import { Navigate, useLocation } from 'react-router';
import { passwordMaxLength } from './authApi';
import { useAuth } from './context';
import './auth.css';

export function LoginPage() {
  const auth = useAuth();
  const state = useLocation().state as { from?: string } | null;
  const destination = state?.from && /^\/(?![\\/])[A-Za-z0-9/-]*(?:\?[^#]*)?$/.test(state.from) &&
    !state.from.startsWith('/login') ? state.from : '/dashboard';
  if (auth.user) return <Navigate to={destination} replace />;
  return <main className="workspace-login">
    <Card title="SOC GraphRAG">
      <h1>Đăng nhập</h1>
      {auth.error && <Alert type="error" title={auth.error} />}
      <Form layout="vertical" onFinish={({username,password}) => void auth.login(username,password)}>
        <Form.Item name="username" label="Tên đăng nhập" rules={[{required:true}]}>
          <Input autoComplete="username" maxLength={128} autoFocus />
        </Form.Item>
        <Form.Item name="password" label="Mật khẩu" rules={[
          { required: true, message: 'Nhập mật khẩu.' },
          { validator: async (_, password: string | undefined) => {
            if (password && [...password].length > passwordMaxLength) {
              throw new Error(`Mật khẩu được dài tối đa ${passwordMaxLength} ký tự.`);
            }
          } },
        ]}>
          <Input.Password autoComplete="current-password" />
        </Form.Item>
        <Button type="primary" htmlType="submit" loading={auth.busy} block>Đăng nhập</Button>
      </Form>
    </Card>
  </main>;
}

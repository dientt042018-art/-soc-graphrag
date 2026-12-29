import { Alert, Button, Modal } from 'antd';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ApiError, onSessionExpired, replaceSession } from '../../shared/api/client';
import { me, signIn, signOut, type Session } from './authApi';
import { AuthContext, type Draft } from './context';

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<Session | null>(null);
  const [status, setStatus] = useState<'checking' | 'authenticated' | 'anonymous'>('checking');
  const [generation, setGeneration] = useState(0);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [error, setError] = useState('');
  const draft = useRef<Draft | null>(null);
  const active = useRef<Session | null>(null);
  const channel = useRef<BroadcastChannel>(null);

  function adopt(next: Session | null) {
    if (active.current?.csrf_token !== next?.csrf_token) {
      replaceSession(next?.csrf_token);
      draft.current = null;
      setGeneration(value => value + 1);
    }
    active.current = next;
    setUser(next);
    setStatus(next ? 'authenticated' : 'anonymous');
    if (!next) setConfirm(false);
  }

  useEffect(() => {
    const bus = new BroadcastChannel('soc-workspace-auth');
    const controller = new AbortController();
    let checking = false;
    let revalidate = false;
    channel.current = bus;
    const expire = () => {
      if (!active.current) return;
      adopt(null);
      setError('Phiên đã kết thúc. Hãy đăng nhập lại.');
      bus.postMessage('session-changed');
    };
    onSessionExpired(expire);
    async function reconcile() {
      if (checking || controller.signal.aborted) return;
      checking = true;
      try {
        const verified = await me(controller.signal);
        if (!controller.signal.aborted && !revalidate) adopt(verified);
      } catch (err) {
        if (controller.signal.aborted || (err instanceof DOMException && err.name === 'AbortError')) return;
        if (err instanceof ApiError && err.status === 401) adopt(null);
        else if (!active.current) {
          adopt(null);
          setError('Chưa kết nối được dịch vụ đăng nhập.');
        }
      } finally {
        checking = false;
        if (revalidate && !controller.signal.aborted) {
          revalidate = false;
          void reconcile();
        }
      }
    }
    bus.onmessage = () => {
      adopt(null);
      if (checking) revalidate = true;
      else void reconcile();
    };
    function recheck() {
      if (active.current && document.visibilityState === 'visible') void reconcile();
    }
    window.addEventListener('focus', recheck);
    const timer = window.setInterval(recheck, 30000);
    void reconcile();
    return () => {
      controller.abort();
      bus.close();
      window.removeEventListener('focus', recheck);
      window.clearInterval(timer);
      onSessionExpired();
    };
  }, []);

  async function login(username: string, password: string) {
    setBusy(true);
    setError('');
    try {
      adopt(await signIn(username, password));
      channel.current?.postMessage('session-changed');
    } catch (err) {
      setError(err instanceof ApiError && err.status === 429 ? 'Thử quá nhiều lần. Hãy thử lại sau.'
        : err instanceof ApiError && err.status === 401 ? 'Tên đăng nhập hoặc mật khẩu không hợp lệ.'
        : 'Chưa đăng nhập được. Hãy thử lại.');
    } finally { setBusy(false); }
  }

  async function finish(save: boolean) {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      if (save && !(await draft.current?.save())) {
        if (active.current) setError('Chưa lưu được bản nháp. Kiểm tra trạng thái lưu và thử lại.');
        return;
      }
      if (!active.current) return;
      await signOut();
      adopt(null);
      channel.current?.postMessage('session-changed');
    } catch {
      if (active.current) setError('Chưa xác nhận được đăng xuất với máy chủ. Hãy thử lại.');
    } finally { setBusy(false); }
  }

  function logout() {
    if (draft.current) setConfirm(true);
    else void finish(false);
  }

  function registerDraft(next: Draft) {
    draft.current = next;
    return () => { if (draft.current === next) draft.current = null; };
  }

  const profile = user && {id:user.id,username:user.username,role:user.role};
  return <AuthContext.Provider value={{ user:profile,status,generation,error:confirm ? '' : error,busy,login,logout,registerDraft }}>
    {children}
    <Modal open={confirm} title="Đồ thị có thay đổi chưa lưu" onCancel={() => { if (!busy) setConfirm(false); }}
      footer={[
        <Button key="stay" disabled={busy} onClick={() => { setError(''); setConfirm(false); }}>Ở lại</Button>,
        <Button key="discard" disabled={busy} danger onClick={() => void finish(false)}>Bỏ thay đổi và đăng xuất</Button>,
        <Button key="save" disabled={busy || draft.current?.busy} type="primary" onClick={() => void finish(true)}>
          Lưu rồi đăng xuất
        </Button>,
      ]}>
      {error && <Alert type="error" title={error} />}
    </Modal>
  </AuthContext.Provider>;
}

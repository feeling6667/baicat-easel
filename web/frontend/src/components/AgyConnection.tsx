import { useEffect, useState } from 'react';
import { fetchAgyStatus, startAgyLogin } from '../lib/api';
import type { AgyStatus } from '../lib/api';

function formatWindow(raw: string): string {
  const lower = raw.toLowerCase();
  if (lower.includes('five hour')) return '5 小时剩余';
  if (lower.includes('weekly')) return '本周剩余';
  return raw;
}

function formatReset(raw?: string): string {
  if (!raw || raw.startsWith('1970-')) return '';
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return '';
  return ` · 重置于 ${date.toLocaleString()}`;
}

export default function AgyConnection({
  installed,
  disabled,
  onRefreshModels,
}: {
  installed: boolean;
  disabled: boolean;
  onRefreshModels: () => void;
}) {
  const [status, setStatus] = useState<AgyStatus | null>(null);
  const [reading, setReading] = useState(false);
  const [launching, setLaunching] = useState(false);
  const [note, setNote] = useState('');
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    let alive = true;
    setReading(true);
    setNote('');
    fetchAgyStatus()
      .then((value) => {
        if (alive) setStatus(value);
      })
      .catch((error) => {
        if (alive) {
          setStatus(null);
          setNote(`读取 AGY 状态失败：${error instanceof Error ? error.message : String(error)}`);
        }
      })
      .finally(() => {
        if (alive) setReading(false);
      });
    return () => {
      alive = false;
    };
  }, [installed, refresh]);

  const handleLogin = async () => {
    setLaunching(true);
    setNote('');
    try {
      const res = await startAgyLogin();
      setNote(res.message);
    } catch (error) {
      setNote(`启动登录失败：${error instanceof Error ? error.message : String(error)}`);
    } finally {
      setLaunching(false);
    }
  };

  const handleRefresh = () => {
    setRefresh((n) => n + 1);
    if (installed) onRefreshModels();
  };

  const summary = reading
    ? '正在检测 AGY CLI 与账号登录状态…'
    : status?.state === 'authenticated'
      ? '已登录 AGY 账号（内置桥接自动生效，换新电脑无需手动配置）'
      : status?.state === 'unauthenticated'
        ? '已检测到 AGY CLI，尚未登录账号'
        : status?.state === 'not_installed'
          ? '未检测到 AGY CLI（请先在新电脑安装 agy）'
          : status?.message || '账号状态暂未确认';

  return (
    <div className="settings-field">
      <span className="settings-field-label">AGY 账号</span>
      <div className="settings-field-body">
        <p className="desc" role="status">{summary}</p>
        {!reading && status?.path && (
          <p className="desc">CLI 路径：<code>{status.path}</code></p>
        )}
        {!reading && status?.quotas?.map((q, idx) => (
          <p className="desc" key={`${q.group}-${q.window}-${idx}`}>
            {q.group} · {formatWindow(q.window)}：<strong>{q.remaining}</strong>
            {formatReset(q.resetsAt)}
          </p>
        ))}
        <div className="settings-native-models">
          <button
            type="button"
            className="btn btn-sm"
            disabled={disabled || launching || !status?.installed}
            onClick={() => void handleLogin()}
          >
            {launching ? '打开登录中…' : status?.state === 'authenticated' ? '重新登录 / 切换账号' : '打开 AGY 登录'}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            disabled={disabled || reading}
            onClick={handleRefresh}
          >
            {reading ? '检测中…' : '刷新状态'}
          </button>
        </div>
        <p className="desc">
          打包迁移到新电脑时，只需安装 AGY CLI 后点击「打开 AGY 登录」（或在终端运行 <code>agy acp --login</code>），登录完成后点击「刷新状态」并「保存底座」即可使用。
        </p>
        {note && <p className="desc" role="status">{note}</p>}
      </div>
    </div>
  );
}

import { useEffect, useMemo, useRef, useState } from 'react';
import { fetchModels, selectModel } from '../lib/api';
import type { ModelOption } from '../lib/api';
import { IconModel, IconCaretDown, IconCheck, IconSearch, IconRefresh } from './icons';

/**
 * 模型选择器：在对话输入框下方选「这一轮/以后用哪个模型」。
 *
 * 两组并列（【本机补丁 2026-10-24 第二版】）：
 *   - 反重力（自带）：走 ACP 底座，engine=acp
 *   - 中转（OpenClaw）：走本地 magpie 网关，engine=openclaw
 * 选哪一组，后端就把底座切到那套引擎。切换几秒完成，上下文不跨引擎。
 */
interface ModelPickerProps {
  value: string;                       // 当前选中的模型 id（空 = 用默认）
  onChange: (modelId: string) => void;
  onCurrentModelChange?: (model: ModelOption | null) => void;
  disabled?: boolean;
}

/** 固定分组顺序：反重力在前，中转在后。 */
const GROUP_ORDER = ['antigravity', 'magpie'];
const GROUP_LABEL: Record<string, string> = {
  antigravity: '反重力（自带）',
  magpie: '中转（OpenClaw）',
  native: '反重力（自带）',
  clinepass: 'ClinePass',
  jiyuan: '基元',
  jiyuan2: '基元 2 号',
  group: '自动路由',
  openai: 'OpenAI 兼容',
};

const ENGINE_LABEL: Record<string, string> = {
  acp: '反重力',
  openclaw: 'OpenClaw（中转）',
};

function groupModels(models: ModelOption[]): { group: string; items: ModelOption[] }[] {
  const map = new Map<string, ModelOption[]>();
  for (const m of models) {
    const g = m.group || 'magpie';
    if (!map.has(g)) map.set(g, []);
    map.get(g)!.push(m);
  }
  const rank = (g: string) => {
    const i = GROUP_ORDER.indexOf(g);
    return i < 0 ? GROUP_ORDER.length : i;
  };
  return [...map.entries()]
    .map(([group, items]) => ({ group, items }))
    .sort((a, b) => rank(a.group) - rank(b.group) || a.group.localeCompare(b.group));
}

export default function ModelPicker({ value, onChange, onCurrentModelChange, disabled }: ModelPickerProps) {
  const [open, setOpen] = useState(false);
  const [models, setModels] = useState<ModelOption[]>([]);
  const [engine, setEngine] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const noticeTimer = useRef<number | null>(null);
  const onCurrentRef = useRef(onCurrentModelChange);
  onCurrentRef.current = onCurrentModelChange;

  const flash = (text: string) => {
    setNotice(text);
    if (noticeTimer.current) window.clearTimeout(noticeTimer.current);
    noticeTimer.current = window.setTimeout(() => setNotice(null), 4000);
  };

  const load = async (refresh = false) => {
    setLoading(true);
    try {
      const r = await fetchModels(refresh);
      setModels(r.models);
      setEngine(r.engine || r.provider || '');
      setError(r.error);
    } catch (e) {
      setError((e as Error).message || '拉取模型列表失败');
    } finally {
      setLoading(false);
    }
  };

  // 首次挂载拉一次（不必等用户点开，好让按钮上直接显示当前模型名）
  useEffect(() => {
    void load(false);
    return () => { if (noticeTimer.current) window.clearTimeout(noticeTimer.current); };
  }, []);

  // 点外面 / 按 Esc 关闭
  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', onDoc);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDoc);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  useEffect(() => { if (open) setTimeout(() => searchRef.current?.focus(), 30); }, [open]);

  const current = models.find((m) => m.id === value);
  const fallback = models.find((m) => m.default);
  useEffect(() => {
    if (!models.length) return;
    onCurrentRef.current?.(current || fallback || models[0] || null);
  }, [models, value, current, fallback]);
  const buttonLabel = current?.label
    || (value ? value.split('/').pop() || value : (fallback ? fallback.label : '默认模型'));

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return models;
    return models.filter((m) => m.id.toLowerCase().includes(q) || m.label.toLowerCase().includes(q));
  }, [models, query]);

  const sections = useMemo(() => groupModels(filtered), [filtered]);

  const pick = async (m: ModelOption | null) => {
    setOpen(false);
    setSaving(true);
    try {
      const target = m?.engine || engine;
      const res = await selectModel(m ? m.id : '', m?.engine);
      onChange(m ? m.id : '');
      const next = res.engine || target || '';
      setEngine(next);
      if (m && next && next !== engine) {
        flash(`已切到${ENGINE_LABEL[next] || next}，下一轮对话生效；这段对话会一起带过去`);
      }
    } catch (e) {
      setError((e as Error).message || '保存失败');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="model-picker" ref={rootRef}>
      <button
        type="button"
        className={`model-picker-btn ${open ? 'is-open' : ''}`}
        onClick={() => !disabled && setOpen((o) => !o)}
        disabled={disabled || saving}
        title={value ? `当前模型：${value}` : '使用默认模型（在配置里指定）'}
      >
        <IconModel size={13} />
        <span className="model-picker-label">{saving ? '切换中…' : buttonLabel}</span>
        <IconCaretDown size={12} className="model-picker-caret" />
      </button>

      {notice && <div className="model-picker-toast">{notice}</div>}

      {open && (
        <div className="model-picker-pop" role="dialog">
          <div className="model-picker-head">
            <IconSearch size={13} />
            <input
              ref={searchRef}
              className="model-picker-search"
              placeholder="搜模型…（如 argon / claude / deepseek）"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <button
              type="button" className="model-picker-refresh" title="刷新模型列表"
              onClick={() => void load(true)}
            >
              <IconRefresh size={13} />
            </button>
          </div>

          <div className="model-picker-list">
            {loading && <div className="model-picker-note">正在读取模型列表…</div>}

            {!loading && error && (
              <div className="model-picker-note err">
                {error}<br />点右上角刷新重试。
              </div>
            )}

            {!loading && models.length === 0 && (
              <div className="model-picker-note">没有拿到任何模型。</div>
            )}

            {!loading && filtered.length === 0 && models.length > 0 && (
              <div className="model-picker-note">没匹配到「{query}」。</div>
            )}

            {!loading && sections.map((sec) => (
              <div className="model-picker-group" key={sec.group}>
                <div className="model-picker-group-title">
                  {GROUP_LABEL[sec.group] || sec.group}
                  {sec.items[0]?.engine === engine && <span className="model-picker-group-tag">当前引擎</span>}
                </div>
                {sec.items.map((m) => (
                  <button
                    type="button"
                    key={m.id}
                    className={`model-picker-item ${m.id === value ? 'is-current' : ''}`}
                    onClick={() => void pick(m)}
                    title={m.id}
                  >
                    <span className="model-picker-item-name">{m.label}</span>
                    {m.id === value && <IconCheck size={13} />}
                  </button>
                ))}
              </div>
            ))}
          </div>

          <div className="model-picker-foot">
            两套模型只能同时用一个引擎；换引擎会新开一段原生会话，这段对话的内容会一起带过去。
          </div>

          {value && (
            <button type="button" className="model-picker-reset" onClick={() => void pick(null)}>
              恢复默认模型
            </button>
          )}
        </div>
      )}
    </div>
  );
}

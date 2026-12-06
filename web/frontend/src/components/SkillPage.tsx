import { useState, useEffect, useMemo } from 'react';
import type { ComponentType } from 'react';
import { fetchSkills, fetchSkillModules, saveSkillModules, restartGateway } from '../lib/api';
import type { SkillItem, SkillModulesState, SkillModule } from '../lib/api';
import SkillDrawer from './SkillDrawer';
import { displayName } from '../lib/skillDisplayNames';
import { planningSkillIcons } from './skillIconsPlanning';
import { produceSkillIcons } from './skillIconsProduce';
import { publishSkillIcons } from '../lib/skillIconsPublish';
import { brandSkillIcons } from './skillIconsBrand';
import {
  IconSearch, IconCompass, IconSkills, IconSend, IconChart, IconLayers,
  IconVideo, IconImage, IconMusic, IconMic, IconText, IconLayout, IconProfile, IconOutputs,
  IconCaretDown,
  IconAlgorithmUpdates, IconCompetitorAnalysis, IconContentGap, IconPlatformDiff, IconEventCalendar,
  IconNewsIntel, IconRssFeed, IconTrendingTopics, IconAudienceUgc,
} from './icons';

interface SkillPageProps {
  persona: string;
}

type IconC = ComponentType<{ size?: number }>;
type LayerMeta = { key: string; label: string; Icon: IconC; color: string };

const LAYERS: LayerMeta[] = [
  { key: 'discover', label: '发现', Icon: IconSearch, color: 'var(--layer-discover)' },
  { key: 'plan', label: '策划', Icon: IconCompass, color: 'var(--layer-plan)' },
  { key: 'produce', label: '制作', Icon: IconSkills, color: 'var(--layer-produce)' },
  { key: 'publish', label: '发布', Icon: IconSend, color: 'var(--layer-publish)' },
  { key: 'attribute', label: '归因', Icon: IconChart, color: 'var(--layer-attribute)' },
  { key: 'general', label: '通用', Icon: IconLayers, color: 'var(--layer-general)' },
];
const LAYER_META: Record<string, LayerMeta> = Object.fromEntries(LAYERS.map((l) => [l.key, l]));
const OTHER: LayerMeta = { key: 'other', label: '其他', Icon: IconLayers, color: 'var(--layer-general)' };

// 分区折叠状态的持久化 key：存「被折叠的 layer key 数组」
const COLLAPSE_KEY = 'easel_skills_collapsed';

// 读取被折叠的 layer key 列表。
// 容错：localStorage 不可用、内容不是合法 JSON、解析结果不是数组、元素不是字符串，
// 一律退回「全部展开」（返回空数组），绝不抛错。
function readCollapsedLayers(): string[] {
  try {
    const raw = window.localStorage.getItem(COLLAPSE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter((v): v is string => typeof v === 'string');
  } catch {
    // 读取/解析失败时退回全部展开
    return [];
  }
}

// 写回折叠状态。仅在用户手动点击标题行时调用（搜索期的自动展开不写回）。
// 写入失败（隐私模式、配额满）时静默降级为「仅当前会话内存态生效」。
function writeCollapsedLayers(keys: string[]): void {
  try {
    window.localStorage.setItem(COLLAPSE_KEY, JSON.stringify(keys));
  } catch {
    // 忽略写入失败：不影响本次会话内的折叠交互
  }
}
const specific: Record<string, IconC> = {
    'skill-algorithm-updates': IconAlgorithmUpdates,
    'skill-competitor-analysis': IconCompetitorAnalysis,
    'skill-content-gap-analysis': IconContentGap,
    'skill-cross-platform-diff': IconPlatformDiff,
    'skill-event-calendar': IconEventCalendar,
    'skill-news-intelligence': IconNewsIntel,
    'skill-rss-aggregator': IconRssFeed,
    'skill-trending-topics': IconTrendingTopics,
    'skill-ugc-discovery': IconAudienceUgc,
    ...planningSkillIcons,
    ...produceSkillIcons,
    ...publishSkillIcons,
    ...brandSkillIcons,
};

// 按 skill 名关键词映射线性图标（无匹配退回层图标）
function iconFor(name: string, LayerIcon: IconC): IconC {
  const n = name.toLowerCase();
  if (Object.hasOwn(specific, n)) return specific[n];
  const map: [RegExp, IconC][] = [
    [/video|clip|reframe|highlight|beat|slideshow|intro|chapter/, IconVideo],
    [/image|img|photo|poster|infographic|comparison|meme|remove-bg|green-screen|enhance/, IconImage],
    [/music|audio|bgm|mix|denoise/, IconMusic],
    [/voice|tts|clone|subtitle/, IconMic],
    [/card|xhs|xiaohongshu|note/, IconLayout],
    [/copy|writ|text|polish|condens|style|format|content/, IconText],
    [/chart|data|report|roi|analy|insight|scor/, IconChart],
    [/publish|upload|wechat|zhihu|bilibili|douyin|kuaishou|channel/, IconSend],
    [/rss|trend|news|discover|ugc|competitor|hot/, IconSearch],
    [/profile|persona|brand|position|audience/, IconProfile],
    [/schedul|calendar|plan|strategy|campaign|matrix/, IconCompass],
    [/asset|template|batch|doc|mindmap|link/, IconOutputs],
  ];
  for (const [re, C] of map) if (re.test(n)) return C;
  return LayerIcon;
}

const LAYER_DESC: Record<string, string> = {
  discover: '发现层技能', plan: '策划层技能', produce: '制作层技能',
  publish: '发布层技能', attribute: '归因层技能', general: '通用技能', other: '技能',
};

export default function SkillPage({ persona }: SkillPageProps) {
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState<string | null>(null);
  // 用户手动折叠的分区 key（初始从 localStorage 容错读取；读不到即全部展开）
  const [collapsedLayers, setCollapsedLayers] = useState<string[]>(readCollapsedLayers);

  // 模块开关：draft 是面板上正在编辑的集合，saved 是已写进配置的集合
  const [modules, setModules] = useState<SkillModulesState | null>(null);
  const [draft, setDraft] = useState<Set<string>>(new Set());
  const [saving, setSaving] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [notice, setNotice] = useState('');
  const [moduleError, setModuleError] = useState('');

  const load = () => {
    fetchSkills().then(setSkills).catch(() => setError('加载 SKILL 列表失败'));
  };
  const loadModules = () => {
    fetchSkillModules()
      .then((state) => {
        setModules(state);
        setDraft(new Set(state.modules.filter((m) => m.enabled).map((m) => m.id)));
      })
      .catch(() => setModuleError('加载模块开关失败'));
  };
  useEffect(() => { load(); loadModules(); }, []);

  const dirty = useMemo(() => {
    if (!modules) return false;
    const saved = modules.modules.filter((m) => m.enabled).map((m) => m.id);
    return saved.length !== draft.size || saved.some((id) => !draft.has(id));
  }, [modules, draft]);

  const toggleModule = (id: string) => {
    setNotice('');
    setDraft((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  const saveModules = async () => {
    setSaving(true);
    setModuleError('');
    try {
      const res = await saveSkillModules([...draft]);
      if (!res.ok) {
        setModuleError(res.applied?.error || '写入 OpenClaw 配置失败');
        return;
      }
      setModules(res.modules);
      setDraft(new Set(res.modules.modules.filter((m) => m.enabled).map((m) => m.id)));
      load();
      const needRestart = res.modules.needsGatewayRestart !== false;
      setNotice(needRestart
        ? `已保存，${res.disabledSkills} 个技能对 agent 关闭。点「重启网关」后新对话生效。`
        : `已保存，${res.disabledSkills} 个技能对 agent 关闭。下一轮对话直接生效，不用重启。`);
    } catch {
      setModuleError('保存失败');
    } finally {
      setSaving(false);
    }
  };

  const doRestart = async () => {
    setRestarting(true);
    try {
      const res = await restartGateway();
      setNotice(res.ok ? '网关已重启，新对话会按新的模块开关加载。' : (res.note || '网关未就绪'));
    } catch {
      setNotice('重启失败，请手动运行 scripts/gateway.ps1 restart');
    } finally {
      setRestarting(false);
    }
  };

  const allOn = () => {
    if (!modules) return;
    setNotice('');
    setDraft(new Set(modules.modules.map((m) => m.id)));
  };

  // 按 draft 现算「还能用几个技能」：技能可跨模块，取并集，与后端保存后的算法一致
  const draftSkillCount = useMemo(() => {
    if (!modules) return 0;
    const set = new Set<string>();
    for (const m of modules.modules) if (draft.has(m.id)) m.skills.forEach((s) => set.add(s));
    return set.size;
  }, [modules, draft]);

  // 面板分组：先按平台（保持后端顺序），再放通用模块
  const moduleGroups = useMemo(() => {
    if (!modules) return [] as { name: string; items: SkillModule[] }[];
    const order: string[] = [];
    const byName: Record<string, SkillModule[]> = {};
    for (const m of modules.modules) {
      const name = m.platform || '通用';
      if (!byName[name]) { byName[name] = []; order.push(name); }
      byName[name].push(m);
    }
    return order.map((name) => ({ name, items: byName[name] }));
  }, [modules]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return skills;
    return skills.filter((s) =>
      s.name.toLowerCase().includes(q) || (s.description || '').toLowerCase().includes(q) || displayName(s.name).toLowerCase().includes(q));
  }, [skills, query]);

  const grouped = useMemo(() => {
    const g: Record<string, SkillItem[]> = {};
    for (const s of filtered) {
      const key = Object.hasOwn(LAYER_META, s.layer) ? s.layer : 'other';
      (g[key] ||= []).push(s);
    }
    return g;
  }, [filtered]);

  const orderedLayers = [...LAYERS, OTHER].filter((l) => grouped[l.key]?.length);
  const needApiCount = skills.filter((s) => s.needsApi && !s.apiConfigured).length;

  const collapsedSet = useMemo(() => new Set(collapsedLayers), [collapsedLayers]);
  // 搜索中：所有命中分区强制展开，不读手动折叠态，也不写回 localStorage
  const searching = query.trim().length > 0;
  const isCollapsed = (key: string) => !searching && collapsedSet.has(key);

  // 唯一的折叠态写入点：用户点击标题行。写 localStorage 只发生在这里。
  const toggleLayer = (key: string) => {
    const next = collapsedLayers.includes(key)
      ? collapsedLayers.filter((k) => k !== key)
      : [...collapsedLayers, key];
    setCollapsedLayers(next);
    writeCollapsedLayers(next);
  };

  return (
    <div className="skills-page">
      <div className="skills-page-head">
        <h1 className="page-title">技能库</h1>
        <p className="page-subtitle">
          共 {skills.length} 个技能，按流水线层分区浏览。点卡片查看说明、就地运行；
          标 <span className="badge badge-warn" style={{ padding: '1px 7px' }}>需 API</span> 的需先配置密钥
          {needApiCount > 0 && `（当前 ${needApiCount} 个待配置）`}。
        </p>
        <div className="skill-search">
          <span className="skill-search-ic"><IconSearch size={16} /></span>
          <input
            className="field"
            placeholder="搜索技能名或描述…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          {query && <button className="btn btn-ghost btn-sm" onClick={() => setQuery('')}>清除</button>}
        </div>
      </div>

      {modules && (
        <div className="skill-modules">
          <div className="skill-modules-head">
            <div>
              <div className="skill-modules-title">模块开关</div>
              <div className="skill-modules-sub">
                关掉的模块，agent 在提示词、slash 命令和每轮候选里都看不到。
                当前 {draft.size}/{modules.totalModules} 个模块开，{draftSkillCount}/{modules.totalSkills} 个技能可用。
              </div>
            </div>
            <div className="skill-modules-actions">
              {dirty && (
                <button className="btn btn-primary btn-sm" onClick={saveModules} disabled={saving}>
                  {saving ? '保存中…' : '保存并应用'}
                </button>
              )}
              <button className="btn btn-ghost btn-sm" onClick={allOn}>全部开启</button>
            </div>
          </div>

          {notice && (
            <div className="skill-modules-note">
              {notice}
              {modules.needsGatewayRestart && (
                <button className="btn btn-ghost btn-sm" onClick={doRestart} disabled={restarting}>
                  {restarting ? '重启中…' : '重启网关'}
                </button>
              )}
            </div>
          )}
          {moduleError && <div className="skill-modules-note" style={{ color: 'var(--red)' }}>{moduleError}</div>}

          {moduleGroups.map((group) => (
            <div className="skill-module-group" key={group.name}>
              <div className="skill-module-group-title">{group.name}</div>
              <div className="skill-module-list">
                {group.items.map((m) => {
                  const on = draft.has(m.id);
                  return (
                    <div className={`skill-module-row${on ? '' : ' is-off'}`} key={m.id}>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={on}
                        aria-label={`${m.title} 模块`}
                        className="settings-permission-switch"
                        onClick={() => toggleModule(m.id)}
                        title={on ? '关掉：这条线的技能对 agent 隐藏' : '打开：这条线的技能可以被调用'}
                      >
                        <span className="settings-permission-switch__thumb" />
                      </button>
                      <span className="skill-module-name">{m.title}</span>
                      <span className="skill-module-count">{m.count}</span>
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      )}

      {error && <div style={{ color: 'var(--red)', maxWidth: 1100, margin: '16px auto' }}>{error}</div>}

      <div className="skills-body">
        {orderedLayers.length === 0 && !error && (
          <div className="empty-state" style={{ height: 240 }}>
            <div className="empty-icon"><IconSearch size={40} /></div>
            <p>没有匹配「{query}」的技能</p>
          </div>
        )}

        {orderedLayers.map((layer) => {
          const open = !isCollapsed(layer.key);
          const gridId = `sk-grid-${layer.key}`;
          return (
            <section key={layer.key}>
              <button
                type="button"
                className="section-title sk-section-head"
                aria-expanded={open}
                aria-controls={gridId}
                onClick={() => toggleLayer(layer.key)}
              >
                <span className="section-ic" style={{ color: layer.color }}><layer.Icon size={15} /></span>
                {layer.label}
                <span className="sk-count" style={{ color: 'var(--text-tertiary)', fontWeight: 500 }}>· {grouped[layer.key].length}</span>
                <span className={`sk-caret${open ? '' : ' is-collapsed'}`} aria-hidden="true">
                  <IconCaretDown size={14} />
                </span>
              </button>
              <div id={gridId} className={`skill-grid sk-grid${open ? '' : ' is-collapsed'}`}>
                {grouped[layer.key].map((s) => {
                  const meta = Object.hasOwn(LAYER_META, s.layer) ? LAYER_META[s.layer] : OTHER;
                  const Icon = iconFor(s.name, meta.Icon);
                  const alert = s.needsApi && !s.apiConfigured;
                  return (
                    <div
                      key={s.name}
                      className={`card card-hover skill-card${s.enabled === false ? ' is-disabled' : ''}`}
                      style={{ ['--layer-color' as string]: meta.color }}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); setSelected(s.name); } }}
                      onClick={() => setSelected(s.name)}
                    >
                      {alert && <div className="skill-card-alert" title="需要配置 API key">!</div>}
                      <div className="skill-card-icon" style={{ color: meta.color }}><Icon size={19} /></div>
                      <div className="skill-card-name">{displayName(s.name)}</div>
                      <div className="skill-card-rawname">{s.name}</div>
                      <div className="skill-card-desc">{s.description?.trim() || LAYER_DESC[layer.key]}</div>
                      <div className="skill-card-foot">
                        {s.enabled === false && <span className="badge">未启用</span>}
                        {s.needsApi && (s.apiConfigured
                          ? <span className="badge badge-ok">已配置</span>
                          : <span className="badge badge-warn">需 API</span>)}
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>
          );
        })}
      </div>

      {selected && (
        <SkillDrawer
          skillName={selected}
          persona={persona}
          onClose={() => setSelected(null)}
          onConfigured={load}
        />
      )}
    </div>
  );
}

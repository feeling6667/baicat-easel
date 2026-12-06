import { useState, useEffect, useRef } from 'react';
import type { ChatSession } from '../lib/store';
import type { PersonaItem } from '../lib/api';
import type { ComponentType } from 'react';
import {
  IconChat, IconSkills, IconOutputs, IconAccounts, IconProfile,
  IconNewChat, IconEdit, IconArchive, IconUnarchive, IconTrash, IconChevron,
  IconDashboard, IconIdea, IconArena,
} from './icons';
import { IconGear } from './settingsIcons';
import ThemeToggle from './ThemeToggle';

// 手机通过隧道/远程代理访问时，刚唤醒那几秒请求容易失败一次（比如 InstaBox 的
// machine_cooldown：机器刚被唤醒还没完全起来）。logo/挂件图标原来是一张裸 <img>，
// 失败一次就卡成浏览器的裂图标志，不会自己恢复——除非用户手动刷新整页。这里加个
// 自动重试：失败后按退避延迟重新挂 src（带缓存破坏参数），重试几次还不行就换成
// 一个不依赖网络的本地小图标，不再是碍眼的裂图。
const RETRY_DELAYS_MS = [1500, 4000, 9000];

function BrandIcon({ className, alt, onClick, title }: {
  className: string; alt: string; onClick?: () => void; title?: string;
}) {
  const [attempt, setAttempt] = useState(0);
  const [failed, setFailed] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => () => { if (timerRef.current) clearTimeout(timerRef.current); }, []);

  const handleError = () => {
    if (attempt >= RETRY_DELAYS_MS.length) { setFailed(true); return; }
    const delay = RETRY_DELAYS_MS[attempt];
    timerRef.current = setTimeout(() => setAttempt((n) => n + 1), delay);
  };

  if (failed) {
    // 本地兜底：不再发网络请求，纯文字/emoji，不会再失败第二次。
    return (
      <span className={className} onClick={onClick} title={title}
        style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontSize: '1.1em' }}>
        🐱
      </span>
    );
  }
  const src = `./static/baicat-icon.png${attempt ? `?retry=${attempt}` : ''}`;
  return <img className={className} src={src} alt={alt} onClick={onClick} title={title} onError={handleError} />;
}

export type Page = 'dashboard' | 'chat' | 'arena' | 'trends' | 'ideas' | 'calendar' | 'publish' | 'breakdown' | 'douyin' | 'overseas' | 'skills' | 'outputs' | 'accounts' | 'profile';

interface SidebarProps {
  personas: PersonaItem[];
  selectedPersona: string;
  onPersonaChange: (persona: string) => void;
  onNewProfile: () => void;
  currentPage: Page;
  onPageChange: (page: Page) => void;
  sessions: ChatSession[];
  activeSessionId: string | null;
  onSessionSelect: (id: string) => void;
  onSessionDelete: (id: string) => void;
  onSessionRename: (id: string, title: string) => void;
  onSessionArchive: (id: string, archived: boolean) => void;
  onNewChat: () => void;
  gatewayStatus: string;
  apiDirect: boolean;
  agentRuntime: string;
  onOpenSettings: () => void;
}

// 主导航分两组：上半是每天都要用的（写东西的地方），下半是查资料/配环境时才去的。
// 热点雷达 / 内容日历 / 发布中心 仍然收在「工作台」里。
type NavItem = { page: Page; Icon: ComponentType<{ size?: number }>; label: string };
const NAV_GROUPS: { title: string; items: NavItem[] }[] = [
  {
    title: '日常',
    items: [
      { page: 'dashboard', Icon: IconDashboard, label: '工作台' },
      { page: 'chat', Icon: IconChat, label: '对话' },
      { page: 'arena', Icon: IconArena, label: '多模型赛马' },
      { page: 'ideas', Icon: IconIdea, label: '选题库' },
      { page: 'outputs', Icon: IconOutputs, label: '内容库' },
    ],
  },
  {
    title: '资料',
    items: [
      { page: 'skills', Icon: IconSkills, label: '技能库' },
      { page: 'accounts', Icon: IconAccounts, label: '账号' },
      { page: 'profile', Icon: IconProfile, label: '画像' },
    ],
  },
];

// 侧边栏收起状态（桌面/平板）：手动选过就记住；没选过时窄屏默认收起、宽屏默认展开。
const SIDEBAR_KEY = 'easel_sidebar_collapsed';
const NARROW_QUERY = '(max-width: 900px)';
// 手机导航：比上面那个“窄栏收起”更窄的一档——真正的手机宽度下，
// 窄栏也嫌占地方，直接收成一个圆挂件，点开再铺满盖在内容上面。
const MOBILE_QUERY = '(max-width: 680px)';

function readCollapsed(): boolean {
  try {
    const raw = localStorage.getItem(SIDEBAR_KEY);
    if (raw === '1') return true;
    if (raw === '0') return false;
  } catch {
    /* localStorage 不可用（隐私模式等）：退回按屏幕宽度判断 */
  }
  return window.matchMedia(NARROW_QUERY).matches;
}

function readMobile(): boolean {
  try { return window.matchMedia(MOBILE_QUERY).matches; } catch { return false; }
}

export default function Sidebar({
  personas,
  selectedPersona,
  onPersonaChange,
  onNewProfile,
  currentPage,
  onPageChange,
  sessions,
  activeSessionId,
  onSessionSelect,
  onSessionDelete,
  onSessionRename,
  onSessionArchive,
  onNewChat,
  gatewayStatus,
  apiDirect,
  agentRuntime,
  onOpenSettings,
}: SidebarProps) {
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [showArchived, setShowArchived] = useState(false);
  const [collapsed, setCollapsed] = useState<boolean>(readCollapsed);
  const [isMobile, setIsMobile] = useState<boolean>(readMobile);
  const [mobileOpen, setMobileOpen] = useState(false);

  // 手机/非手机的边界会随窗口大小变化（转屏、开发者工具调宽度等），实时跟着更新。
  useEffect(() => {
    const mq = window.matchMedia(MOBILE_QUERY);
    const onChange = () => setIsMobile(mq.matches);
    if (mq.addEventListener) mq.addEventListener('change', onChange);
    else mq.addListener(onChange); // 旧版 Safari 兼容
    return () => {
      if (mq.removeEventListener) mq.removeEventListener('change', onChange);
      else mq.removeListener(onChange);
    };
  }, []);

  const toggleCollapsed = () => {
    setCollapsed((v) => {
      const next = !v;
      try { localStorage.setItem(SIDEBAR_KEY, next ? '1' : '0'); } catch { /* 记不住也不影响本次交互 */ }
      return next;
    });
  };

  // 手机上点导航项/新对话/选对话，顺手把挂件收回去——选完东西面板还铺在屏幕上没人想要。
  const closeMobile = () => { if (isMobile) setMobileOpen(false); };
  const goPage = (page: Page) => { onPageChange(page); closeMobile(); };
  const selectSession = (id: string) => { onSessionSelect(id); closeMobile(); };
  const newChat = () => { onNewChat(); closeMobile(); };

  const startRename = (s: ChatSession) => { setRenamingId(s.id); setRenameValue(s.title); };
  const commitRename = () => {
    if (renamingId) onSessionRename(renamingId, renameValue);
    setRenamingId(null);
  };

  const active = sessions.filter((s) => !s.archived && (s.messages.length > 0 || s.id === activeSessionId));
  const archived = sessions.filter((s) => s.archived);

  const renderItem = (s: ChatSession, isArchived: boolean) => {
    if (renamingId === s.id) {
      return (
        <div key={s.id} className="session-item">
          <input
            className="session-rename-input"
            value={renameValue}
            autoFocus
            onChange={(e) => setRenameValue(e.target.value)}
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => {
              if (e.key === 'Enter') commitRename();
              else if (e.key === 'Escape') setRenamingId(null);
            }}
            onBlur={commitRename}
          />
        </div>
      );
    }
    return (
      <div
        key={s.id}
        className={`session-item ${s.id === activeSessionId ? 'active' : ''}`}
        onClick={() => selectSession(s.id)}
      >
        <span className="session-item-title">{s.title}</span>
        <div className="session-actions">
          <button className="session-act" title="重命名"
            onClick={(e) => { e.stopPropagation(); startRename(s); }}><IconEdit size={14} /></button>
          <button className="session-act" title={isArchived ? '取消归档' : '归档'}
            onClick={(e) => { e.stopPropagation(); onSessionArchive(s.id, !isArchived); }}>
            {isArchived ? <IconUnarchive size={14} /> : <IconArchive size={14} />}
          </button>
          <button className="session-act danger" title="删除"
            onClick={(e) => { e.stopPropagation(); onSessionDelete(s.id); }}><IconTrash size={14} /></button>
        </div>
      </div>
    );
  };

  const sidebarClass = [
    'sidebar',
    !isMobile && collapsed ? 'is-collapsed' : '',
    isMobile ? 'is-mobile' : '',
    isMobile && mobileOpen ? 'is-open' : '',
  ].filter(Boolean).join(' ');

  return (
    <>
      {/* 手机上收起时：只留这一个圆挂件，不占布局宽度（position: fixed），点一下展开全部导航 */}
      {isMobile && !mobileOpen && (
        <button
          type="button"
          className="sidebar-pendant"
          onClick={() => setMobileOpen(true)}
          aria-label="展开导航"
          aria-expanded={false}
          title="展开导航"
        >
          <BrandIcon className="sidebar-pendant-icon" alt="" />
          <span className={`status-dot ${gatewayStatus === 'connected' ? '' : 'offline'}`} />
        </button>
      )}
      {/* 展开时盖一层半透明遮罩：点遮罩等于点收起 */}
      {isMobile && mobileOpen && (
        <div className="overlay" style={{ background: 'var(--overlay)', zIndex: 490 }} onClick={() => setMobileOpen(false)} />
      )}
      <div className={sidebarClass}>
        <div className="sidebar-header">
          <div className="sidebar-logo">
            {/* 底色已抠掉：浅色主题用墨字版，深色主题用白字版，否则白字在浅底上看不见 */}
            <img className="sidebar-logo-brand for-light" src="./static/baicat-logo-onlight.png" alt="BaiCat 白猫子" />
            <img className="sidebar-logo-brand for-dark" src="./static/baicat-logo-ondark.png" alt="" />
            {/* 手机展开态下，点这个头像图标 = 收回成挂件（和点挂件展开对应） */}
            <BrandIcon
              className="sidebar-logo-icon"
              alt=""
              onClick={isMobile ? () => setMobileOpen(false) : undefined}
              title={isMobile ? '收起导航' : undefined}
            />
            <ThemeToggle />
          </div>
          <select
            className="persona-select"
            value={selectedPersona}
            onChange={(e) => {
              if (e.target.value === '__new__') { onNewProfile(); return; }
              onPersonaChange(e.target.value);
            }}
            title="选择用户画像（一个对话对应一个画像：切换会新建一个对话）"
          >
            <option value="">通用模式</option>
            {personas.map((p) => (
              <option key={p.name} value={p.name}>{p.name}</option>
            ))}
            <option value="__new__">+ 新建画像…</option>
          </select>
        </div>

        <nav className="sidebar-nav" id="sidebar-nav">
          {NAV_GROUPS.map((group) => (
            <div className="nav-group" key={group.title}>
              <div className="nav-group-label">{group.title}</div>
              {group.items.map(({ page, Icon, label }) => (
                <button
                  key={page}
                  className={`nav-item ${currentPage === page ? 'active' : ''}`}
                  aria-current={currentPage === page ? 'page' : undefined}
                  onClick={() => goPage(page)}
                  title={collapsed && !isMobile ? label : undefined}
                >
                  <span className="nav-icon"><Icon size={18} /></span>
                  <span className="nav-label">{label}</span>
                </button>
              ))}
            </div>
          ))}
        </nav>

        <div className="sidebar-section">
          <div className="sidebar-section-header">
            <span className="sidebar-section-title">对话</span>
            <button className="new-chat-btn" onClick={newChat} title="新建对话">
              <IconNewChat size={13} /> 新对话
            </button>
          </div>
          {active.map((s) => renderItem(s, false))}

          {archived.length > 0 && (
            <>
              <div className="archived-header" onClick={() => setShowArchived((v) => !v)}>
                <span className={`archived-chevron ${showArchived ? 'open' : ''}`}><IconChevron size={12} /></span>
                已归档 · {archived.length}
              </div>
              {showArchived && archived.map((s) => renderItem(s, true))}
            </>
          )}
        </div>

        <div className="sidebar-status">
          <span className={`status-dot ${gatewayStatus === 'connected' ? '' : 'offline'}`} />
          <span className="sidebar-status-text">{gatewayStatus === 'connected'
            ? (apiDirect ? '仅聊天模式已配置' : agentRuntime !== 'openclaw' ? `${agentRuntime} CLI 已安装` : '网关已连接')
            : gatewayStatus === 'disconnected'
              ? (apiDirect ? 'API 配置不完整' : agentRuntime !== 'openclaw' ? `${agentRuntime} CLI 未配置` : '网关离线')
              : '连接中…'}</span>
          <button className="settings-gear" onClick={onOpenSettings} title="设置（模型 · 环境 · 更多）">
            <IconGear size={13} /> <span className="gear-label">设置</span>
          </button>
          <button
            type="button"
            className="sidebar-collapse-btn"
            onClick={() => { if (isMobile) setMobileOpen(false); else toggleCollapsed(); }}
            aria-expanded={isMobile ? mobileOpen : !collapsed}
            aria-controls="sidebar-nav"
            aria-label={isMobile ? '收起导航' : (collapsed ? '展开侧边栏' : '收起侧边栏')}
            title={isMobile ? '收起导航' : (collapsed ? '展开侧边栏' : '收起侧边栏')}
          >
            <span className="sidebar-collapse-ic"><IconChevron size={14} /></span>
          </button>
        </div>
      </div>
    </>
  );
}

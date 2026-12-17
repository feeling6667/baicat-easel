import { parsePersonas } from './personas';

function getBasePath(): string {
  const path = window.location.pathname;
  const cleaned = path.replace(/\/index\.html$/, '').replace(/\/$/, '');
  return cleaned;
}

const BASE = getBasePath();

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

async function request<T>(url: string, options?: RequestInit): Promise<T> {
  // 全部是动态应用接口（登录态/数据等），禁止浏览器 HTTP 缓存——否则 /api/accounts 等可能被启发式
  // 缓存住旧响应（曾表现为“扫码登录后卡片仍显示未登录”）。调用方可用 options.cache 覆盖。
  const res = await fetch(`${BASE}${url}`, { cache: 'no-store', ...options });
  if (!res.ok) {
    // 优先显示后端返回的实质错误信息（FastAPI 的 {detail}），而不是无意义的 "API error: 400"
    let detail = '';
    try {
      const j = await res.json();
      detail = (j && (j.detail || j.message)) || '';
    } catch {
      /* 响应体不是 JSON，忽略 */
    }
    throw new ApiError(detail || `请求失败（${res.status} ${res.statusText}）`, res.status);
  }
  return res.json() as Promise<T>;
}

export interface StatusResponse {
  gateway: boolean;
  transport?: string;
  runtime?: string;
  skills: SkillItem[];
  personas: PersonaItem[];
}

export interface HarnessSettingsResponse {
  runtime: string;
  models: Record<string, string>;
  sandbox: string;
  codex_auto_approve: boolean;
  codex_effort?: string;
  locked: boolean;
  agents: { id: string; label: string; protocol: string; installed: boolean; install_hint: string }[];
}

export function fetchHarnessSettings(): Promise<HarnessSettingsResponse> {
  return request('/api/settings/harness');
}

export interface HarnessModel {
  id: string;
  label: string;
  default: boolean;
  efforts?: string[];
  defaultEffort?: string;
  inputModalities?: string[];
}

export function fetchHarnessModels(runtime: string): Promise<{ runtime: string; models: HarnessModel[] }> {
  return request(`/api/settings/harness/models/${encodeURIComponent(runtime)}`, { method: 'POST' });
}

export function saveHarnessSettings(runtime: string, model: string, sandbox: string, codexAutoApprove?: boolean, codexEffort?: string): Promise<HarnessSettingsResponse> {
  return request('/api/settings/harness', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ runtime, model, sandbox, codex_auto_approve: codexAutoApprove, codex_effort: codexEffort }),
  });
}

export interface CodexStatus {
  state: 'authenticated' | 'unauthenticated' | 'external' | 'unknown';
  authType?: string;
  windows: { window: string; usedPercent: number; windowDurationMins?: number; resetsAt?: number }[];
  quotaNote?: string;
  error?: { code: string; message: string };
}

export function fetchCodexStatus(): Promise<CodexStatus> {
  return request('/api/settings/harness/codex/status');
}

export interface AgyQuotaItem {
  group: string;
  window: string;
  remaining: string;
  resetsAt?: string;
}

export interface AgyStatus {
  installed: boolean;
  state: 'authenticated' | 'unauthenticated' | 'not_installed' | 'unknown';
  path: string;
  quotas: AgyQuotaItem[];
  message: string;
}

export interface AgyLoginResult {
  ok: boolean;
  launched: boolean;
  command: string;
  message: string;
}

export function fetchAgyStatus(): Promise<AgyStatus> {
  return request('/api/settings/harness/agy/status');
}

export function startAgyLogin(): Promise<AgyLoginResult> {
  return request('/api/settings/harness/agy/login', { method: 'POST' });
}

export interface CodexLoginState {
  id?: string;
  state: 'idle' | 'starting' | 'pending' | 'success' | 'failed' | 'expired' | 'cancelled' | 'logging_out' | 'logged_out' | 'unknown';
  method?: 'browser' | 'device';
  authUrl?: string;
  userCode?: string;
  message?: string;
}

export function fetchCodexLogin(): Promise<CodexLoginState> {
  return request('/api/settings/harness/codex/login');
}

export function startCodexLogin(method: 'browser' | 'device'): Promise<CodexLoginState> {
  return request('/api/settings/harness/codex/login', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ method }),
  });
}

export function cancelCodexLogin(id: string): Promise<CodexLoginState> {
  return request('/api/settings/harness/codex/login/cancel', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id }),
  });
}

export function logoutCodex(): Promise<CodexLoginState> {
  return request('/api/settings/harness/codex/logout', { method: 'POST' });
}

export function probeCodex(model: string, effort: string): Promise<{
  ok: boolean; model?: string; elapsedMs?: number; error?: { code: string; message: string };
}> {
  return request('/api/settings/harness/codex/probe', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model, effort }),
  });
}

export interface PersonaItem {
  name: string;
  description: string;
}

export interface PersonaDetail {
  name: string;
  content: string;
}

export interface SkillItem {
  name: string;
  description: string;
  layer: string;
  needsApi: boolean;
  apiConfigured: boolean;
  /** 所属模块 id（平台×形态 / 通用），可能为空（未登记，默认启用） */
  modules?: string[];
  /** 模块开关的结果：false = agent 看不到这个技能 */
  enabled?: boolean;
}

export interface SkillModule {
  id: string;
  title: string;
  platform: string;
  form: string;
  skills: string[];
  count: number;
  enabled: boolean;
}

export interface SkillModulesState {
  modules: SkillModule[];
  unmapped: string[];
  enabledModules: number;
  totalModules: number;
  enabledSkills: number;
  totalSkills: number;
  /** 当前对话引擎：openclaw / acp（AGY）/ api */
  runtime?: string;
  /** 只有 openclaw 需要重启网关；acp / api 下一轮自动生效 */
  needsGatewayRestart?: boolean;
}

export interface ApiKeySpec {
  env: string;
  label: string;
  required: boolean;
  secret: boolean;
  configured: boolean;
  masked: string;   // 脱敏值或非 secret 明文
  choices: string[];
}

export interface ApiProviderSpec {
  id: string;
  name: string;
  keys: ApiKeySpec[];
}

export interface ApiSpec {
  label: string;
  settings: ApiKeySpec[];
  providers: ApiProviderSpec[];
}

export interface SkillDetail {
  name: string;
  layer: string;
  description: string;
  body: string;
  needsApi: boolean;
  apiConfigured: boolean;
  apiSpec: ApiSpec | null;
}

export type FileKind = 'text' | 'image' | 'video' | 'audio' | 'binary';

/** 顶层项目目录的 .easel.json 展示头（供内容库富展示）。 */
export interface OutputMeta {
  title?: string;
  summary?: string;
  platform?: string;
  kind?: string;             // article|xhs-note|video|cards|poster|audio|other
  status?: string;           // draft|ready|published
  tags?: string[];
  cover?: string;            // outputs 下相对路径（后端已解析存在性）
  deliverables?: string[];   // 成品文件名（项目根相对）
  deliverablePaths?: string[];  // 成品的 outputs 相对路径（后端已解析存在性）
}

/** 产物树节点：文件或目录（目录带 children，可无限嵌套点开）。 */
export interface OutputNode {
  name: string;
  type: 'dir' | 'file';
  path: string;              // outputs 下的相对路径，如 "short-drama/监控诡影/episodes/ep01"
  mtime?: number;
  kind?: FileKind;           // 仅 file
  size?: number;             // 仅 file
  children?: OutputNode[];   // 仅 dir
  fileCount?: number;        // 仅 dir：递归文件数
  meta?: OutputMeta;         // 仅顶层项目 dir
}

/** @deprecated 用 OutputNode（type==='file'）。保留别名减少改动面。 */
export type OutputFile = OutputNode;

export interface OutputContent {
  path: string;
  content: string;
  kind: FileKind;
  isBinary: boolean;
}

export interface SkillResponse {
  response: string;
}

export interface ProfileBuildResponse {
  created: boolean;
  name: string;
  async?: boolean;
  status?: string;
  log?: string;
}

export interface ProfileBuildStatus {
  state: 'running' | 'done' | 'failed' | 'unknown';
  log: string;
}

export function fetchStatus(): Promise<StatusResponse> {
  return request<StatusResponse>('/api/status');
}

export function fetchPersonas(): Promise<PersonaItem[]> {
  return request<unknown>('/api/personas').then(parsePersonas);
}

export function fetchPersonaDetail(name: string): Promise<PersonaDetail> {
  return request<PersonaDetail>(`/api/persona/${encodeURIComponent(name)}`);
}

export interface PersonaFile {
  filename: string;
  content: string;
}

export function fetchPersonaFiles(name: string): Promise<{ name: string; files: PersonaFile[] }> {
  return request(`/api/persona/${encodeURIComponent(name)}/files`);
}

export function savePersonaFile(name: string, filename: string, content: string): Promise<{ ok: boolean }> {
  return request(`/api/persona/${encodeURIComponent(name)}/file`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ filename, content }),
  });
}

export function deletePersona(name: string): Promise<{ ok: boolean; deleted: string }> {
  return request(`/api/persona/${encodeURIComponent(name)}`, { method: 'DELETE' });
}

// ---- 热点雷达 ----
export type TrendMode = 'all' | 'resonance';
import { parseTrends, parseTrendSources, parseTrendManagement } from './trendValidation';

async function trendRequest(url: string, options: RequestInit = {}, timeout = 10000): Promise<unknown> {
  try {
    const response = await fetch(`${BASE}${url}`, { cache: 'no-store', ...options, signal: AbortSignal.timeout(timeout) });
    if (!response.body) throw new Error('热点接口未返回数据。');
    const reader = response.body.getReader();
    const chunks: Uint8Array[] = [];
    let size = 0;
    try {
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > 4 * 1024 * 1024) { await reader.cancel(); throw new Error('热点接口响应过大，已停止加载。'); }
        chunks.push(value);
      }
    } finally { reader.releaseLock(); }
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
    let data: unknown;
    try {
      const raw = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
      let depth = 0, quoted = false, escaped = false;
      for (const char of raw) {
        if (quoted) {
          if (escaped) escaped = false;
          else if (char === '\\') escaped = true;
          else if (char === '"') quoted = false;
        } else if (char === '"') quoted = true;
        else if (char === '{' || char === '[') { if (++depth > 24) throw new Error(); }
        else if (char === '}' || char === ']') depth--;
      }
      data = JSON.parse(raw);
    } catch { throw new Error('热点接口响应格式异常，请稍后重试。'); }
    if (!response.ok) {
      const detail = data && typeof data === 'object' && 'detail' in data ? data.detail : null;
      throw new Error(typeof detail === 'string' ? detail.slice(0, 240) : `热点请求失败（${response.status}）`);
    }
    return data;
  } catch (error: unknown) {
    if (error instanceof DOMException && ['TimeoutError', 'AbortError'].includes(error.name)) throw new Error('热点请求超时，请稍后重试。');
    throw error instanceof Error ? error : new Error('热点请求失败，请稍后重试。');
  }
}
export interface TrendItem {
  platform?: string; label?: string; score?: number;
  id: string; title: string; hot: string; url: string; published_at: string | null;
  heat: { value: number | null; text: string; unit: string };
}
export interface TrendGroup {
  platform: string; label: string; items: TrendItem[]; ok: boolean;
  status: 'fresh' | 'stale' | 'error'; stale: boolean; fetched_at: string | null;
  last_attempt_at: number; error: { code: string; message: string } | null;
}
export interface TrendSource {
  id: string; label: string; type: 'python' | 'http' | 'rss'; default: boolean; refresh_seconds: number;
}
export function fetchTrendSources() {
  return trendRequest('/api/trends/sources').then(parseTrendSources);
}
export function fetchTrends(platforms?: string, limit = 12, mode: TrendMode = 'all') {
  return trendRequest(`/api/trends?limit=${limit}&mode=${mode}${platforms === undefined ? '' : `&platforms=${encodeURIComponent(platforms)}`}`, {}, 130000).then(parseTrends);
}
export interface TrendManagedSource {
  id: string; label: string; type: TrendSource['type'] | 'unknown'; enabled: boolean; default: boolean; builtin: boolean;
}
export function fetchTrendManagement() {
  return trendRequest('/api/trends/manage').then(parseTrendManagement);
}
export async function updateTrendSource(value: Record<string, unknown>): Promise<{ id: string }> {
  const result = await trendRequest('/api/trends/manage', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(value),
  }, 15000);
  if (!result || typeof result !== 'object' || !('ok' in result) || result.ok !== true || !('id' in result) || typeof result.id !== 'string' || !/^[a-z0-9][a-z0-9_-]{0,63}$/.test(result.id)) throw new Error('保存结果异常，请刷新数据源列表确认。');
  return { id: result.id };
}

// ---- 内容排期 ----
export interface ScheduleItem {
  id: string; title: string; date: string; platform: string;
  time: string; status: string; note: string;
  kind?: string;          // content（内容/发布）| event（平台活动/节日/特殊日期）
  url?: string;           // 已发布链接
  source?: string;        // manual | publish-page | chat | scheduler
  event_type?: string;    // event 专属：节日/电商/平台活动/行业
  end_date?: string;      // event 专属：活动区间结束日
}
export type ScheduleInput = Omit<ScheduleItem, 'id'>;
export interface ScheduleContext {
  today?: string; window_days?: number; published_recent?: number;
  per_platform?: { platform: string; recent_count: number; last_date: string | null; days_since_last: number | null }[];
  upcoming_schedules?: ScheduleItem[];
  upcoming_events?: ScheduleItem[];
  suggestions?: string[];
}
export function fetchSchedule(): Promise<ScheduleItem[]> {
  return request('/api/schedule');
}
export function fetchScheduleContext(days = 14): Promise<ScheduleContext> {
  return request(`/api/schedule/context?days=${days}`);
}
export function createSchedule(item: ScheduleInput): Promise<ScheduleItem> {
  return request('/api/schedule', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(item),
  });
}
export function updateSchedule(id: string, item: ScheduleInput): Promise<ScheduleItem> {
  return request(`/api/schedule/${encodeURIComponent(id)}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(item),
  });
}
export function deleteSchedule(id: string): Promise<{ ok: boolean }> {
  return request(`/api/schedule/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

// ---- 选题库 ----
/** 互动数据；平台拿不到的指标为 null（或缺失），渲染时需按「无该指标」处理。 */
export interface IdeaStats {
  views?: number | null; likes?: number | null; comments?: number | null;
  collects?: number | null; shares?: number | null;
}
export interface Idea {
  id: string; title: string; note: string; source: string; source_url?: string; status: string; created: number;
  /** 作品链接；老数据可能缺失或为空串。 */
  url?: string;
  stats?: IdeaStats;
}
export type IdeaInput = {
  title: string; note?: string; source?: string; source_url?: string; status?: string; url?: string; stats?: IdeaStats;
};
export function fetchIdeas(): Promise<Idea[]> { return request('/api/ideas'); }
export function createIdea(item: IdeaInput): Promise<Idea> {
  return request('/api/ideas', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(item) });
}
export function updateIdea(id: string, item: IdeaInput): Promise<Idea> {
  return request(`/api/ideas/${encodeURIComponent(id)}`, { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(item) });
}
export function deleteIdea(id: string): Promise<{ ok: boolean }> {
  return request(`/api/ideas/${encodeURIComponent(id)}`, { method: 'DELETE' });
}

// ---- 选题 → 文案（点「做内容」时先读链接）----
/** 「做内容」要带上的一条选题：标题 + 原链接，有备注/来源也一并交出去。 */
export interface TopicRef {
  title: string;
  url?: string;
  note?: string;
  source?: string;
}

export interface LinkComment {
  text: string;
  likes?: number;
  replies?: number;
  author?: string;
  ip?: string;
}

/** link_reader.py 的返回：抖音官方CLI/转写口播、YouTube 取字幕、网页抓正文。 */
export interface LinkReadResult {
  ok: boolean;
  kind?: 'douyin' | 'youtube' | 'article' | string;
  url?: string;
  title?: string;
  author?: string;
  desc?: string;
  /** 口播转写（视频类才有） */
  transcript?: string;
  transcript_source?: string;
  page_texts?: string[];
  incomplete?: boolean;
  cli_auth_required?: boolean;
  video_attachment?: UploadedFile;
  /** 最终交给模型的正文：有转写用转写，否则用简介/网页正文 */
  text?: string;
  chars?: number;
  duration?: number;
  published?: string;
  tags?: string[];
  stats?: IdeaStats;
  comments?: LinkComment[];
  warnings?: string[];
  error?: string;
  cached?: boolean;
  created?: number;
  article_source?: string;
  material_ready?: boolean;
  review?: MaterialReview;
  story_review?: boolean;
}

export function saveArticle(url: string, title: string, text: string): Promise<LinkReadResult> {
  return request('/api/link/article', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url, title, text }),
  });
}

export function readLink(
  url: string,
  opts?: {
    asr?: boolean;
    refresh?: boolean;
    comments?: number;
    model?: string;
    withStats?: boolean;
    preferCli?: boolean;
    keepVideo?: boolean;
    sessionId?: string;
  },
): Promise<LinkReadResult> {
  const payload: Record<string, unknown> = {
    url,
    asr: opts?.asr !== false,
    refresh: opts?.refresh === true,
  };
  if (opts?.comments && opts.comments > 0) payload.comments = opts.comments;
  if (opts?.model) payload.model = opts.model;
  if (opts?.withStats !== undefined) payload.with_stats = opts.withStats;
  if (opts?.preferCli !== undefined) payload.prefer_cli = opts.preferCli;
  if (opts?.keepVideo !== undefined) payload.keep_video = opts.keepVideo;
  if (opts?.sessionId) payload.session_id = opts.sessionId;
  return request('/api/link/read', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

// ---- 抖音官方 CLI（douyin-open-cli）登录态与扫码 ----
export interface DouyinCliStatus {
  installed: boolean;
  logged_in: boolean;
  credential_status?: string;
  expires_at?: string;
  reauthorization_required?: boolean;
  error?: string;
}

export interface DouyinCliLoginResp {
  ok: boolean;
  status: string;
  logged_in: boolean;
  has_qr?: boolean;
  qr_url?: string;
  expires_at?: string;
  verification_url?: string;
  retry_after_seconds?: number;
  error?: string;
}

export function fetchDouyinCliStatus(): Promise<DouyinCliStatus> {
  return request('/api/douyin-cli/status');
}

export function beginDouyinCliLogin(): Promise<DouyinCliLoginResp> {
  return request('/api/douyin-cli/login/begin', { method: 'POST' });
}

export function completeDouyinCliLogin(): Promise<DouyinCliLoginResp> {
  return request('/api/douyin-cli/login/complete', { method: 'POST' });
}

export function fetchSkills(): Promise<SkillItem[]> {
  return request<SkillItem[]>('/api/skills');
}

/** 技能模块（平台 × 形态 + 通用）与开关状态。 */
export function fetchSkillModules(): Promise<SkillModulesState> {
  return request<SkillModulesState>('/api/skills/modules');
}

/** 保存模块开关；返回应用结果（还需重启 gateway 才对新会话生效）。 */
export function saveSkillModules(enabled: string[]): Promise<{
  ok: boolean; modules: SkillModulesState; disabledSkills: number;
  applied: { ok: boolean; changed: number; error?: string; backup?: string };
}> {
  return request('/api/skills/modules', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  });
}

/** 重启本机 gateway，让刚保存的技能开关生效。 */
export function restartGateway(): Promise<{ ok: boolean; gatewayUp?: boolean; note?: string }> {
  return request('/api/gateway/restart', { method: 'POST' });
}

export function fetchSkillDetail(name: string): Promise<SkillDetail> {
  return request<SkillDetail>(`/api/skill/${encodeURIComponent(name)}`);
}

/** 保存 API key 到项目根 .env（仅注册表内变量）。返回各需 API 的 skill 是否已就绪。 */
export function saveEnv(updates: Record<string, string>): Promise<{ ok: boolean; skills: Record<string, boolean> }> {
  return request('/api/env', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ updates }),
  });
}

export function executeSkill(skill: string, input: string, persona?: string): Promise<SkillResponse> {
  return request<SkillResponse>('/api/skill', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ skill, input, persona: persona || undefined }),
  });
}

/** 一次性 agent 任务（返回整段 markdown）——用于一稿多改 / 爆款拆解 / 发布预检等工具型调用。 */
export function runAgent(message: string, persona?: string): Promise<{ response: string }> {
  return request('/api/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ message, persona: persona || undefined }),
  });
}

/** 从表单构建画像（首次引导）。后端写基线 + agent 分析社媒链接增强。 */
export function buildProfile(name: string, form: Record<string, unknown>): Promise<ProfileBuildResponse> {
  return request<ProfileBuildResponse>('/api/profile/build', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, form }),
  });
}

/** 轮询画像 AI 增强进度（构建异步化后用）。 */
export function profileBuildStatus(name: string): Promise<ProfileBuildStatus> {
  return request<ProfileBuildStatus>(`/api/profile/build/status/${encodeURIComponent(name)}`);
}

export function fetchOutputs(): Promise<OutputNode[]> {
  return request<OutputNode[]>('/api/outputs');
}

export function fetchArtifactArchive(path: string, signal?: AbortSignal): Promise<{ paths: string[] }> {
  return request<{ paths: string[] }>(`/api/artifacts/archive?path=${encodeURIComponent(path)}`, { signal });
}

export function fetchOutputContent(path: string): Promise<OutputContent> {
  return request<OutputContent>(`/api/output/${path.split('/').map(encodeURIComponent).join('/')}`);
}

/** 媒体文件（图片/视频/音频/HTML/PDF）的原样 URL，用于 <img>/<video>/iframe/下载。 */
export function mediaUrl(path: string): string {
  return `${BASE}/api/media/${path.split('/').map(encodeURIComponent).join('/')}`;
}

/**
 * 带版本号的媒体 URL。产物会就地重写（重跑某一页、重排 HTML），路径不变而内容变了；
 * 只靠 mediaUrl 时浏览器会拿缓存里的旧字节，表现为「图重画了，界面还是老图」。
 * 把文件 mtime 当版本号拼上去，文件一变 URL 就变，<img> 必然重新拉取。
 */
export function versionedMediaUrl(path: string, mtime?: number): string {
  const url = mediaUrl(path);
  if (!mtime) return url;
  return `${url}${url.includes('?') ? '&' : '?'}v=${mtime}`;
}

/**
 * 内容库网格卡片用的缩略图：图片/视频首帧经服务端缩放缓存后的小图 URL，
 * 代替直接拉原图/整段视频——手机网络下这是加载慢的主因。w 为目标宽度（像素）。
 */
export function thumbUrl(path: string, mtime: number | undefined, w: number): string {
  const url = `${BASE}/api/thumb/${path.split('/').map(encodeURIComponent).join('/')}?w=${w}`;
  return mtime ? `${url}&v=${mtime}` : url;
}

/** 删除内容库里的文件或整个项目目录（系统数据受保护，后端会拒）。 */
export function deleteOutput(path: string): Promise<{ ok: boolean; deleted: string }> {
  return request(`/api/output/${path.split('/').map(encodeURIComponent).join('/')}`, { method: 'DELETE' });
}

export interface OutputMkdirResult { ok: boolean; path: string; name: string }

/** 内容库新建文件夹：parent 为 outputs 相对路径，空串 = 内容库根（新建项目文件夹）。 */
export function createOutputFolder(parent: string, name: string): Promise<OutputMkdirResult> {
  return request('/api/output/mkdir', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ parent, name }),
  });
}

export interface OutputMoveResult { ok: boolean; path: string; name?: string; unchanged?: boolean }

/** 把文件/文件夹移动到另一个文件夹（dest 为 outputs 相对路径，不能为空）。 */
export function moveOutput(path: string, dest: string): Promise<OutputMoveResult> {
  return request('/api/output/move', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path, dest }),
  });
}

/** 下载到本地的直链：文件 → 原文件；文件夹 → 同名 zip（后端带 Content-Disposition）。 */
export function outputDownloadUrl(path: string): string {
  return `${BASE}/api/output/download/${path.split('/').map(encodeURIComponent).join('/')}`;
}

export interface OutputRevealResult {
  ok: boolean;
  /** 是否真的在服务器那台机器上弹出了文件夹窗口 */
  opened: boolean;
  /** opened=false 时的原因（无图形界面 / 缺 xdg-open 等） */
  reason: string;
  /** 文件绝对路径 */
  path: string;
  /** 所在文件夹绝对路径 */
  dir: string;
}

/** 在运行本服务的电脑上打开文件所在文件夹（并尽量选中该文件）。 */
export function revealOutput(path: string): Promise<OutputRevealResult> {
  return request('/api/output/reveal', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path }),
  });
}

export interface UploadedFile { id: string; name: string; path: string; }

/** OpenClaw ask_user 问答题（SSE question 事件 payload）。 */
export interface ChatQuestionOption { label: string; description?: string; }
export interface ChatQuestionItem {
  questionId: string;
  header?: string;
  question: string;
  options?: ChatQuestionOption[];
  multiSelect?: boolean;
}
export interface ChatQuestion {
  id: string;              // gateway question record id (ask_...)
  questions: ChatQuestionItem[];
  expiresAtMs?: number;
  status?: string;
}
export interface ChatQuestionClosed { id: string; status: string; }
export async function answerQuestion(
  payload: { questionId: string; answers: Record<string, string[]>; resolvedBy?: string },
): Promise<{ ok: boolean; error?: string; status?: string; expired?: boolean }> {
  const res = await fetch(`${BASE}/api/chat/question/answer`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({})) as { ok?: boolean; error?: string; status?: string; expired?: boolean };
  return { ok: data.ok === true, error: data.error, status: data.status, expired: data.expired };
}

/** 批量查 question 状态：过滤重放中已解决/已过期的旧题。 */
export async function questionStatus(
  questionIds: string[],
): Promise<Record<string, { status: string }>> {
  if (!questionIds.length) return {};
  try {
    const res = await fetch(`${BASE}/api/chat/question/status`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ questionIds }),
    });
    const data = await res.json().catch(() => ({})) as { ok?: boolean; questions?: Record<string, { status: string }> };
    return data.questions || {};
  } catch {
    return {};
  }
}
/** 上传素材到当前会话的隔离 inbox，返回后端可校验的附件引用。 */
export async function uploadFiles(files: File[], sessionId: string): Promise<UploadedFile[]> {
  const fd = new FormData();
  for (const f of files) fd.append('files', f);
  fd.append('sessionId', sessionId);
  const r = await request<{ ok: boolean; files: UploadedFile[] }>('/api/upload', { method: 'POST', body: fd });
  return r.files;
}

/** 超限文件复制通道：返回与 uploadFiles 同构的附件引用。 */
export interface AdoptedFile { id: string; name: string; path: string; }
export async function adoptOversize(files: File[], sessionId: string): Promise<AdoptedFile[]> {
  const fd = new FormData();
  for (const f of files) fd.append('files', f);
  fd.append('sessionId', sessionId);
  const r = await request<{ ok: boolean; files: AdoptedFile[] }>('/api/upload/local', { method: 'POST', body: fd });
  return r.files;
}

export function deleteSession(sessionKey: string): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(`/api/session/${encodeURIComponent(sessionKey)}`, {
    method: 'DELETE',
  });
}

// ---- 账号登录 ----
export interface AccountItem {
  platform: string;
  name: string;
  backend: string;      // xhs | web | biliup | unsupported
  supported: boolean;
  loggedIn: boolean;
  note: string;
}

export interface LoginStart {
  mode: 'qr' | 'terminal' | 'credentials';   // credentials = 凭证式（公众号 AppID/AppSecret）
  state?: string;       // starting | qr_ready | success | expired | error | unknown
  message?: string;
  qr?: string;          // outputs 下相对路径，用 mediaUrl() 取图
  qrTs?: number;
  configured?: boolean; // 凭证式：是否已配置
}

// ---- 凭证式账号（微信公众号 AppID/AppSecret）----
export interface CredentialStatus {
  configured: boolean;
  appIdMasked: string;
  name: string;
  author: string;
}

/** 读取凭证式平台（公众号）已配置状态（AppSecret 不回传）。 */
export function getCredentials(platform: string): Promise<CredentialStatus> {
  return request<CredentialStatus>(`/api/accounts/${encodeURIComponent(platform)}/credentials`);
}

/** 保存公众号 AppID/AppSecret（后端会调官方接口验证连通性）。 */
export function saveCredentials(
  platform: string,
  payload: { appId: string; appSecret: string; name?: string; author?: string },
): Promise<{ ok: boolean; message: string }> {
  return request(`/api/accounts/${encodeURIComponent(platform)}/credentials`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

/** 启动「公众号后台」扫码登录（数据中心取数用，独立于 AppID 凭证）。返回二维码状态。 */
export function startMpLogin(platform: string): Promise<LoginStatus> {
  return request<LoginStatus>(`/api/accounts/${encodeURIComponent(platform)}/mp-login`, { method: 'POST' });
}

/** 轮询公众号后台扫码登录状态。 */
export function mpLoginStatus(platform: string): Promise<LoginStatus> {
  return request<LoginStatus>(`/api/accounts/${encodeURIComponent(platform)}/mp-login/status`,
    { signal: AbortSignal.timeout(8000) });
}

export interface LoginStatus {
  mode: 'qr';
  state: string;
  message: string;
  qr: string;
  qrTs?: number;
}

export function fetchAccounts(): Promise<AccountItem[]> {
  return request<AccountItem[]>('/api/accounts');
}

export interface AccountWhoami {
  loggedIn: boolean;
  name: string;
  avatar: string;   // 头像 URL（http）或空
}

/** 真校验某平台登录态 + 拉昵称/头像（后端起 headless 浏览器，数秒）。 */
export function accountWhoami(platform: string, force = false): Promise<AccountWhoami> {
  return request<AccountWhoami>(`/api/accounts/${encodeURIComponent(platform)}/whoami${force ? '?force=true' : ''}`);
}

/** 退出登录：删该平台持久化登录态。 */
export function logoutAccount(platform: string): Promise<{ ok: boolean; deleted: string[] }> {
  return request(`/api/logout/${encodeURIComponent(platform)}`, { method: 'POST' });
}

export interface PublishResult {
  ok?: boolean;
  message: string;
  detail?: string;
  async?: boolean;   // true = 异步发布（抖音，可能触发短信验证），需轮询 publishStatus
  pending?: boolean;
}

export interface PublishingPolicy {
  mode: 'manual' | 'automated';
  automaticSubmission: boolean;
}

export function fetchPublishingPolicy(): Promise<PublishingPolicy> {
  return request('/api/publishing-policy');
}

/** Create a local export only; no social platform is contacted. */
export function exportManualPackage(platform: string, payload: {
  title: string; body: string; tags: string; media: string[]; reviewed: boolean;
}): Promise<{ path: string; filename: string; published: false }> {
  return request(`/api/manual-publish/${encodeURIComponent(platform)}/export`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  });
}

/** 一键发布到某平台（真发布，--exec）。media 为 outputs 相对路径数组。
 * 抖音返回 {async:true}，需轮询 publishStatus；其他平台同步返回结果。
 * draft=true 表示存草稿（仅今日头条支持，落后台草稿箱不公开发布）。 */
export function publishNow(
  platform: string,
  payload: { title: string; body: string; media: string[]; tags?: string; draft?: boolean; persona?: string },
): Promise<PublishResult> {
  return request<PublishResult>(`/api/publish/${encodeURIComponent(platform)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export interface PublishStatus {
  mode: 'publish';
  state: string;     // starting | sms_required | verifying | success | error | unknown
  message: string;
}

/** 轮询异步发布状态（抖音）。 */
export function publishStatus(platform: string): Promise<PublishStatus> {
  return request<PublishStatus>(`/api/publish/${encodeURIComponent(platform)}/status`);
}

/** 发布触发短信墙时回填验证码。 */
export function submitPublishSms(platform: string, code: string): Promise<{ ok: boolean }> {
  return request(`/api/publish/${encodeURIComponent(platform)}/sms`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code }),
  });
}

export interface PhoneDevice {
  serial: string;
  brand: string;
  model: string;
  android: string;
  hasDouyin: boolean;
}

export interface PhoneDraftProgress {
  running?: boolean;
  state: 'idle' | 'running' | 'success' | 'error';
  step: string;
  detail: string;
  total?: number;
  done?: number;
  updatedAt?: number;
  result?: {
    ok: boolean;
    device: string;
    mediaCount: number;
    title: string;
    message: string;
  };
}

export function fetchPhoneDraftStatus(): Promise<{ ok: boolean; running: boolean; devices: PhoneDevice[]; progress: PhoneDraftProgress }> {
  return request('/api/phone-draft/status');
}

export function pushPhoneDouyinDraft(payload: {
  path?: string;
  media?: string[];
  title?: string;
  body?: string;
  tags?: string;
  serial?: string;
}): Promise<{ ok: boolean; async: boolean; message: string }> {
  return request('/api/phone-draft/douyin', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function fetchPhoneDouyinProgress(): Promise<PhoneDraftProgress> {
  return request('/api/phone-draft/douyin/progress');
}

export function startLogin(platform: string): Promise<LoginStart> {
  return request<LoginStart>(`/api/login/${encodeURIComponent(platform)}?restart=true`, { method: 'POST' });
}

export function loginStatus(platform: string): Promise<LoginStatus> {
  return request<LoginStatus>(`/api/login/${encodeURIComponent(platform)}/status`,
    { signal: AbortSignal.timeout(8000) });
}

// ---- 归因层：账号创作数据 ----
export interface AnalyticsPlatform {
  platform: string;
  name: string;
  loggedIn: boolean;
}

export interface AccountAnalytics {
  platform: string;
  name: string;
  nickname: string;
  loggedIn: boolean;
  followers: number | null;
  likes: number | null;
  following: number | null;
  posts: number | null;
  metrics: { label: string; value: string | number; vs: string }[];
  notes: { title: string; url: string; cover?: string; stat?: string }[];
  growth: Record<'last' | 'day' | 'week' | 'month' | 'year',
    { followers: number | null; likes: number | null; posts: number | null; since_days: number | null } | null>;
  fetched_at: number;
  warning?: string;
}

/** 支持抓数据的平台 + 各自登录态。 */
export function fetchAnalyticsPlatforms(): Promise<AnalyticsPlatform[]> {
  return request<AnalyticsPlatform[]>('/api/analytics/platforms');
}

/** 抓某平台已登录账号的创作数据，客户端等待时限略长于后端。 */
export function fetchAccountAnalytics(platform: string): Promise<AccountAnalytics> {
  return request<AccountAnalytics>(`/api/analytics/${encodeURIComponent(platform)}`,
    { signal: AbortSignal.timeout(platform === 'wechat-oa' ? 195000 : 105000) });
}

/** 回填短信验证码（登录风控短信墙）：提交后 runner 读走填码继续登录。 */
export function submitLoginSms(platform: string, code: string): Promise<{ ok: boolean }> {
  return request(`/api/login/${encodeURIComponent(platform)}/sms`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code }),
  });
}

/** 用户显式停止：终止后端正在跑的对话 agent，释放会话锁，令下一句能立刻发。 */
export function stopChat(sessionId: string): Promise<{ stopped: boolean }> {
  return request('/api/chat/stop', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId }),
  });
}

export function streamChat(
  message: string,
  persona: string | undefined,
  sessionId: string,
  onToken: (chunk: string) => void,
  onDone: (sessionKey?: string) => void,
  onError: (err: Error) => void,
  onThinking?: (chunk: string) => void,
  onActivity?: (status: string) => void,
  onInterrupted?: () => void,
  turnId?: string,
  resumeOnly = false,
  onRecoveryUnavailable?: () => void,
  attachments: UploadedFile[] = [],
  onQuestion?: (q: ChatQuestion) => void,
  onHeartbeat?: (note: string) => void,
  // progress：本机流式期间「实时输出」增量（后端把 gateway raw 流的累积正文做前缀差分后推送）。
  // 与 token 的区别：token 是最终正文分片，progress 是生成过程中的累积进度，只用于进度行展示。
  onProgress?: (chunk: string) => void,
  // steps：本轮工具调用流水（后端从 openclaw 审计库轮询出的真实执行步骤）。
  // 这是「进行到哪一步」的唯一来源 —— 原始 token 流里没有任何工具事件。
  onSteps?: (steps: { id: string; name: string; status: string; dur_ms?: number | null }[]) => void,
  model?: string,
  onQuestionClosed?: (q: ChatQuestionClosed) => void,
): AbortController {
  const controller = new AbortController();
  let lastEventId = 0;

  const consume = async (res: Response): Promise<boolean> => {
      if (!res.ok) {
        let detail = `Stream error: ${res.status}`;
        try {
          const payload = await res.json() as { detail?: string };
          if (payload.detail) detail = payload.detail;
        } catch { /* non-JSON error */ }
        const error = new Error(detail) as Error & { status?: number };
        error.status = res.status;
        throw error;
      }
      const reader = res.body?.getReader();
      if (!reader) throw new Error('No response body');

      const decoder = new TextDecoder();
      let buffer = '';
      let currentEvent = '';
      let currentId = 0;
      let dataLines: string[] = [];

      const dispatch = () => {
        if (!currentEvent || dataLines.length === 0) return false;
        if (currentId > lastEventId) lastEventId = currentId;
        const data = dataLines.join('\n');
        if (currentEvent === 'token') {
          try { onToken(JSON.parse(data) as string); } catch { onToken(data); }
        } else if (currentEvent === 'thinking' && onThinking) {
          try { onThinking(JSON.parse(data) as string); } catch { onThinking(data); }
        } else if (currentEvent === 'activity' && onActivity) {
          try { onActivity(JSON.parse(data) as string); } catch { onActivity(data); }
        } else if (currentEvent === 'question' && onQuestion) {
          // 防御：question 事件负载必须是对象且带 questions 数组。旧后端重放流曾把
          // question 双层序列化（JSON.parse 后得到字符串），透传会渲染出无法作答的
          // 空壳卡片——宁可不显示，交给用户手动追问。
          try {
            const q = JSON.parse(data) as ChatQuestion;
            if (q && typeof q === 'object' && Array.isArray(q.questions)) onQuestion(q);
          } catch { /* 解析失败忽略 */ }
        } else if (currentEvent === 'question_closed' && onQuestionClosed) {
          try {
            const closed = JSON.parse(data) as ChatQuestionClosed;
            if (closed && typeof closed.id === 'string' && typeof closed.status === 'string') onQuestionClosed(closed);
          } catch {}
        } else if (currentEvent === 'heartbeat') {
          // 防呆心跳：独立于 activity/thinking，仅作「未卡住」提示，不覆盖真实状态。
          if (onHeartbeat) { try { onHeartbeat(JSON.parse(data) as string); } catch { onHeartbeat(data); } }
        } else if (currentEvent === 'progress' && onProgress) {
          // 实时输出进度（本机流式期间唯一有内容的通道）：payload 是差分后的增量文本。
          try { onProgress(JSON.parse(data) as string); } catch { onProgress(data); }
        } else if (currentEvent === 'steps' && onSteps) {
          // 执行流水：payload 是 { runId, steps: [...] }；只取 steps，runId 用于后端判重。
          try {
            const payload = JSON.parse(data) as { steps?: unknown };
            const list = Array.isArray(payload?.steps) ? payload.steps : [];
            onSteps(list as { id: string; name: string; status: string; dur_ms?: number | null }[]);
          } catch { /* 负载异常就跳过这一帧，不要打断主流 */ }
        } else if (currentEvent === 'error') {
          let msg = '执行失败';
          try { msg = JSON.parse(data) as string; } catch { msg = data; }
          onError(new Error(msg));
          return true;
        } else if (currentEvent === 'done') {
          try { onDone((JSON.parse(data) as { sessionKey?: string }).sessionKey); } catch { onDone(); }
          return true;
        }
        return false;
      };

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split(/\r?\n/);
        buffer = lines.pop() || '';

        for (const line of lines) {
          if (line === '') {
            if (dispatch()) return true;
            currentEvent = ''; currentId = 0; dataLines = [];
          } else if (line.startsWith('id:')) currentId = Number(line.slice(3).trim()) || 0;
          else if (line.startsWith('event:')) currentEvent = line.slice(6).trim();
          else if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''));
        }
      }
      buffer += decoder.decode();
      if (buffer) {
        for (const line of buffer.split(/\r?\n/)) {
          if (line.startsWith('id:')) currentId = Number(line.slice(3).trim()) || 0;
          else if (line.startsWith('event:')) currentEvent = line.slice(6).trim();
          else if (line.startsWith('data:')) dataLines.push(line.slice(5).replace(/^ /, ''));
        }
      }
      return dispatch();
  };

  void (async () => {
    const started = Date.now();
    let first = !resumeOnly;
    while (!controller.signal.aborted) {
      try {
        const res = first
          ? await fetch(`${BASE}/api/chat/stream`, {
              method: 'POST', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ message, persona: persona || undefined, sessionId, turnId, attachments, model: model || undefined }),
              signal: controller.signal,
            })
          : await fetch(`${BASE}/api/chat/jobs/${encodeURIComponent(turnId || '')}/stream?after=${lastEventId}`, {
              signal: controller.signal,
            });
        // jobs 流 404 = 任务记录不存在（后端重启丢日志 / 首发请求 5xx 没起 supervisor）。
        // 必须终结：旧逻辑依赖 onRecoveryUnavailable（新发送不传），不传时静默落进
        // 无限重试（1s 一次 ×130 分钟），onError 永不触发，会话卡死在「自动续接」。
        if (!first && res.status === 404) {
          if (onRecoveryUnavailable) onRecoveryUnavailable();
          else onError(new Error('任务记录不存在或已失效，无法续接；请重新发送'));
          return;
        }
        if (await consume(res)) return;
      } catch (err: unknown) {
        if (err instanceof Error && err.name === 'AbortError') return;
        const status = (err as Error & { status?: number })?.status;
        if (first && status && status >= 400 && status < 500) {
          onError(err instanceof Error ? err : new Error('请求失败'));
          return;
        }
      }
      first = false;
      // Backend chat runs may spend 5 minutes waiting for a session lock and then
      // run for 2 hours. Keep reconnecting for the same end-to-end budget.
      if (!turnId || Date.now() - started >= 130 * 60 * 1000) {
        onError(new Error('连接中断，自动重连超时'));
        return;
      }
      onInterrupted?.();
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
  })();

  return controller;
}

/** Persisted state is historical evidence, not a worker liveness check. */
export interface ChatRun {
  turn_id: string;
  tracking: 'persisted' | 'legacy';
  state: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled' | 'interrupted' | 'unknown';
  backend?: string;
  version?: number;
  can_resume: false;
}

export function fetchChatRun(turnId: string, signal?: AbortSignal): Promise<ChatRun> {
  return request(`/api/chat/jobs/${encodeURIComponent(turnId)}`, { signal });
}

export function updateChatRun(turnId: string, action: 'reconcile' | 'cancel-queued', version: number): Promise<ChatRun> {
  return request(`/api/chat/jobs/${encodeURIComponent(turnId)}/${action}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ expected_version: version }),
  });
}

/** 取某会话最近一轮的完整结果（SSE 断线后据此取回）。 */
export function fetchLastTurn(sessionId: string, turnId?: string): Promise<{ status: string; text: string; turn_id?: string }> {
  const query = turnId ? `?turn_id=${encodeURIComponent(turnId)}` : '';
  return request(`/api/chat/last/${encodeURIComponent(sessionId)}${query}`);
}

/** 打开对话时预热带 agent（只拉起进程，不花 token）。失败不影响正常对话。 */
export function warmChat(sessionId: string): Promise<{ warmed: boolean; reason?: string }> {
  return request('/api/chat/warm', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sessionId }),
  });
}

// ═══ 设置面板 · 环境安装（install_tool 引擎桥） ═══

export interface EnvTool {
  id: string;
  state: 'ok' | 'missing' | 'no_dir' | 'fail';
  version: string | null;
  detail: string | null;
  name: string;
  group: string;
  group_name?: string;
  desc: string;
  big?: boolean;
}

export interface EnvToolsResponse {
  python: string;
  tools: EnvTool[];
  cachedAt?: number;
}

export function fetchEnvTools(refresh = false): Promise<EnvToolsResponse> {
  return request(`/api/env/tools${refresh ? '?refresh=1' : ''}`);
}

export interface EnvJobResult {
  id: string;
  state: 'ok' | 'fail';
  version?: string | null;
  strategy?: string | null;
  detail?: string | null;
}

export interface EnvJob {
  jobId: string;
  id: string;
  state: 'running' | 'ok' | 'fail';
  lines: string[];
  result: EnvJobResult | null;
  started: number;
  ended: number | null;
}

export function startEnvInstall(id: string): Promise<{ jobId: string; id: string; state: string }> {
  return request('/api/env/install', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id }),
  });
}

export function fetchEnvJob(jobId: string): Promise<EnvJob> {
  return request(`/api/env/job/${encodeURIComponent(jobId)}`);
}

// ═══ 设置面板 · 模型通道（只读 + 真自测） ═══

export interface ModelRow {
  slot?: string;
  order: number;
  name: string;
  sub: string;
  type: string;
  model: string;
  baseUrl: string;
  keyMasked: string;
  role: string;
  result: string;
  protocol?: string;
  thinking?: boolean;
  thinkingFormat?: string;
  keyNew?: string;
  keyNew2?: string;
  key2Label?: string;
  key2Masked?: string;
  modelEditable?: boolean;
  baseEditable?: boolean;
  baseOptional?: boolean;
  adv?: boolean;
  deletable?: boolean;
}

export interface ModelSaveRow {
  slot: string;
  name?: string;
  model: string;
  baseUrl: string;
  key: string;
  key2?: string;
  primary?: boolean;
  /** 自定义供应商上游协议：openai（默认）| anthropic */
  protocol?: string;
  thinking?: boolean;
  thinkingFormat?: string;
}

export interface ModelSaveResponse extends ModelChannelsResponse {
  ok: boolean;
  note?: string;
}

export function saveModelConfig(channel: string, rows: ModelSaveRow[]): Promise<ModelSaveResponse> {
  return request('/api/settings/models/save', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ channel, rows }),
  });
}

export interface ModelChannelRows { rows: ModelRow[] }

export interface ModelChannelsResponse {
  transport?: 'api' | 'openclaw';
  channels: {
    chat: ModelChannelRows;
    transcribe: ModelChannelRows;
    image?: ModelChannelRows;
    video?: ModelChannelRows;
    music?: ModelChannelRows;
    speech?: ModelChannelRows;
  };
  primary: string;
}

export function fetchModelChannels(runtime?: string): Promise<ModelChannelsResponse> {
  return request(`/api/settings/models${runtime ? `?runtime=${encodeURIComponent(runtime)}` : ''}`);
}

export function saveChatTransport(transport: 'api' | 'openclaw'): Promise<ModelChannelsResponse> {
  return request('/api/settings/chat/transport', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ transport }),
  });
}

// ═══ 生图：多套 API（开关选一套，后端写回 .env 的 IMG_*） ═══

export interface ApiProfile {
  id: string;
  name: string;
  baseUrl: string;
  model: string;
  keyMasked: string;
  enabled: boolean;
}

export interface ApiProfileEntryInput {
  id?: string;
  name: string;
  baseUrl: string;
  model: string;
  key: string;
  enabled: boolean;
}

export interface ApiProfilesResponse {
  entries: ApiProfile[];
  note?: string;
}

export function fetchApiProfiles(): Promise<ApiProfilesResponse> {
  return request('/api/settings/api-profiles');
}

export function saveApiProfiles(entries: ApiProfileEntryInput[]): Promise<ApiProfilesResponse> {
  return request('/api/settings/api-profiles', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ entries }),
  });
}

/** 打开某一套（endpoint 会把其余全部关掉并立刻写进 .env）。传空 id = 全部关掉。 */
export function activateApiProfile(id: string): Promise<ApiProfilesResponse> {
  return request('/api/settings/api-profiles/activate', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id }),
  });
}

// ── 网络代理设置（EASEL_PROXY；更多设置页） ─────────────────────────

export interface ProxySettings {
  proxy: string;                       // 生效中的代理地址，空串=未配置
  source: 'env' | 'envfile' | 'none';  // env=启动环境固定（只读）；envfile=.env 持久化
}

export function fetchProxySettings(): Promise<ProxySettings> {
  return request('/api/settings/proxy');
}

export function saveProxySettings(proxy: string): Promise<{ ok: boolean; proxy: string; source: string }> {
  return request('/api/settings/proxy', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ proxy }),
  });
}

// （保存接口见上方 saveModelConfig）

export interface SelftestResult { baseUrl: string; ok: boolean; ms: number; detail?: string }

export function runChannelSelftest(channel: string): Promise<{ channel: string; results: SelftestResult[]; testedAt: number }> {
  return request('/api/settings/models/selftest', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ channel }),
  });
}

export interface LocalAgentModel {
  id: string;
  name: string;
  contextWindow?: number | null;
}

export interface LocalAgentInfo {
  id: string;
  label: string;
  installed: boolean;
  command: string;
  path: string;
  openclawProvider: string | null;
  configProvider?: string | null;
  supported: boolean;
  /** Independent execution engine; supported/configured still refer to OpenClaw providers. */
  nativeRuntime?: string | null;
  configured: boolean;
  usableWithoutKey: boolean;
  loginHint: string;
  models?: LocalAgentModel[];
}

export function fetchLocalAgents(): Promise<{
  agents: LocalAgentInfo[];
  installedCount: number;
  usableWithoutKeyCount: number;
  usableWithoutKey: string[];
}> {
  return request('/api/settings/local-agents');
}

export function enableLocalAgent(id: string, model = ''): Promise<{ ok: boolean; note: string; agent: LocalAgentInfo }> {
  return request('/api/settings/local-agents/enable', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id, model }),
  });
}

export interface ModelsFetchResponse { baseUrl: string; models: string[]; fetchedAt: number }

/**
 * 拉取某供应商的模型列表（自定义供应商免手打模型名）。
 * key 留空时后端按 slot 从已存配置里取（用户不用为了拉列表重贴一遍 Key）。
 */
export function fetchAvailableModels(
  baseUrl: string, key: string, protocol: string, slot = '',
  name = '',
): Promise<ModelsFetchResponse> {
  return request('/api/settings/models/available', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ baseUrl, key, protocol, slot, name }),
  });
}

// ─────────────────────────────────────────────────────────────────────────
// 对话页「选模型」下拉（本机补丁）
// 与上面的 settings 系列分工不同：这里管「这轮用哪个模型」，只写 .env 的
// EASEL_AGENT_MODEL，后端每轮加 --model 覆盖，不动 openclaw.json 默认值。
// ─────────────────────────────────────────────────────────────────────────
export interface ModelOption {
  id: string;      // magpie 上的原始 id，如 clinepass/cline-pass/glm-5.3-flash
  label: string;   // 显示名
  group: string;   // 分组：antigravity（反重力自带）/ magpie（本地中转）
  engine?: string; // 选它要用的引擎：acp / openclaw（后端决定，前端只管透传）
  arg: string;     // 归一化后传给 openclaw --model 的形式（带 magpie/ 前缀）
  default?: boolean; // 原生底座：是不是它自己的默认模型
  supportsVideo?: boolean; // 是否支持直接看附件视频原片
}

export interface ModelList {
  models: ModelOption[];
  current: string;        // 当前记着的模型 id（空 = 用默认）
  currentArg: string;
  provider: string;
  engine?: string;        // 当前在跑的引擎
  baseUrl: string;
  error: string | null;   // 连不上时的原因（前端友好提示用）
}

/** 读可选的模型清单（refresh=true 绕过后端 60 秒缓存）。 */
export function fetchModels(refresh = false): Promise<ModelList> {
  return request(`/api/models${refresh ? '?refresh=true' : ''}`);
}

/** 记住选中的模型，并切到它所属的引擎；传空串 = 恢复默认。 */
export function selectModel(model: string, engine?: string): Promise<{ ok: boolean; current: string; arg?: string; engine?: string }> {
  return request('/api/models/select', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(engine ? { model, engine } : { model }),
  });
}

// ── 抖音数据采集（skill-douyin-data）──

export interface DouyinRun {
  file: string;
  kind: string;
  key: string;
  count: number;
  at: string;
  size: number;
}

export interface DouyinStatus {
  has_token: boolean;
  runs: DouyinRun[];
}

export interface DouyinResult {
  ok: boolean;
  file: string;
  kind: string;
  count: number;
  items: Record<string, unknown>[];
  truncated: boolean;
  summary: { total_likes: number; max_likes: number; avg_likes: number };
  log: string;
}

export interface DouyinRunReq {
  mode: 'user' | 'comments' | 'search' | 'feed';
  sec_user_id?: string;
  aweme_id?: string;
  keyword?: string;
  limit?: number;
  push?: boolean;
}

export function fetchDouyinStatus(): Promise<DouyinStatus> {
  return request('/api/douyin/status');
}

export function runDouyin(payload: DouyinRunReq): Promise<DouyinResult> {
  return request('/api/douyin/run', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function douyinDownloadUrl(name: string): string {
  return `${BASE}/api/douyin/download/${encodeURIComponent(name)}`;
}

export function douyinExportUrl(name: string): string {
  return `${BASE}/api/douyin/export/${encodeURIComponent(name)}`;
}

// ── 海外选题情报（skill-overseas-intel / Weir API）──

export interface OverseasUsage {
  balance: number;
  reserved: number;
  available: number;
  freeGrant?: { granted: number; remaining: number; resetsAt: string } | null;
  tier: string;
  spendingPaused: boolean;
}

export interface OverseasRun {
  file: string;
  kind: string;
  key: string;
  count: number;
  at: string;
  size: number;
}

export interface OverseasStatus {
  has_key: boolean;
  usage: OverseasUsage | null;
  runs: OverseasRun[];
}

export interface OverseasResult {
  ok: boolean;
  file: string;
  kind: string;
  count: number;
  items: Record<string, unknown>[];
  truncated: boolean;
  pushed: boolean;
  credits: { charged: number; remaining: number } | null;
  summary: { total_likes: number; max_likes: number; avg_likes: number };
  log: string;
}

export interface OverseasRunReq {
  mode: 'x-search' | 'reddit-search' | 'x-user' | 'reddit-user' | 'subreddit';
  query?: string;
  subreddit?: string;
  user?: string;
  lang?: string;
  sort?: string;
  time_window?: string;
  min_likes?: number;
  limit?: number;
  push?: boolean;
}

export function fetchOverseasStatus(): Promise<OverseasStatus> {
  return request('/api/overseas/status');
}

export function refreshOverseasUsage(): Promise<OverseasUsage> {
  return request('/api/overseas/usage');
}

export function runOverseas(payload: OverseasRunReq): Promise<OverseasResult> {
  return request('/api/overseas/run', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function overseasDownloadUrl(name: string): string {
  return `${BASE}/api/overseas/download/${encodeURIComponent(name)}`;
}

// ---- 多模型赛马（工作台固定入口）----
export interface ArenaModelOption {
  id: string;
  name: string;
  group: string;
}

export interface ArenaConfigResp {
  story_editor?: boolean;
  reviewed_candidates?: boolean;
  story_review?: boolean;
  selected: string[];
  available: ArenaModelOption[];
  magpie_error?: string | null;
}

export interface ArenaHistoryItem {
  dir_name: string;
  snippet: string;
  count: number;
  running: boolean;
  mtime: number;
}

export interface ArenaCandidatePage {
  kind?: string;
  title?: string;
  narration?: string;
  visual_zh?: string;
  dialogues?: { speaker?: string; text?: string }[];
}

export type StorySource = 'own' | 'submission' | 'external' | 'fiction';

export interface ArenaCandidate {
  delivery_status: 'ready' | 'pending' | 'revise' | 'failed' | 'legacy';
  revised?: boolean;
  revision_error?: string;
  candidate_id: string;
  picked?: boolean;
  layout_review?: { summary: string; issues?: NonNullable<ArenaCandidate['review']>['issues'] };
  layout_warnings?: string[];
  copy_check?: { passed: boolean; messages: string[] };
  review?: {
    model: string;
    verdict: 'pass' | 'revise' | 'pending';
    summary: string;
    issues: { where: string; quote: string; problem: string; suggestion: string }[];
  };
  index: number;
  model: string;
  assigned_tag: string;
  ok: boolean;
  elapsed_s: number;
  endpoint?: string;
  error?: string;
  gates?: {
    copy_gate_passed: boolean;
    copy_gate_violations: number;
    structure_sb_passed: boolean;
    structure_cp_passed: boolean;
    structure_violations?: unknown[];
    p1_chars: number;
    quote_leak_pages?: number[];
  };
  data?: {
    flavor?: string;
    opening_style?: string;
    full_story?: string;
    note?: string;
    additions?: string[];
    storyboard?: {
      topic?: string;
      structure_tag?: string;
      pages?: ArenaCandidatePage[];
    };
    copy?: {
      title?: string;
      body?: string;
      tags?: string[];
      note?: string;
    };
  };
}

export interface ArenaStatusResp {
  dir_name: string;
  running: boolean;
  error?: string;
  models: string[];
  source: string;
  source_url?: string;
  candidates: ArenaCandidate[];
  source_origin?: string;
  source_type?: StorySource;
  note?: string;
  profile?: string;
  plan?: {
    focus?: string;
    matches?: { id: string; name: string; use: string; level: string; evidence: string[] }[];
  };
}

export function fetchArenaConfig(): Promise<ArenaConfigResp> {
  return request('/api/arena/config');
}

export function saveArenaConfig(models: string[]): Promise<{ ok: boolean; selected: string[] }> {
  return request('/api/arena/config', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ models }),
  });
}

export function fetchArenaHistory(): Promise<{ items: ArenaHistoryItem[] }> {
  return request('/api/arena/history');
}

export function saveStoryFeedback(dir_name: string, candidate: ArenaCandidate, kind: 'approved' | 'rejected', note: string) {
  return request('/api/arena/feedback', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ dir_name, index: candidate.index, candidate_id: candidate.candidate_id, kind, note }),
  });
}

type ReviewLevel = 'strong' | 'medium' | 'weak' | 'not_applicable';
interface ReviewRow { id: string; label: string; level: ReviewLevel; reason: string; evidence: string[] }
export interface MaterialReview {
  review_id: string;
  model: string;
  expires: number;
  completeness: { reason: string; missing: string[] };
  progression: { status: 'resolved' | 'open' | 'thin' | 'unclear'; cause: string; action: string; response: string; change: string; evidence: string[] };
  story: ReviewRow[];
  audience: ReviewRow[];
  visual: { level: ReviewLevel; reason: string; scenes: { description: string; evidence: string[] }[] };
  factual_support: { level: ReviewLevel; risk: string; unsupported_elements: string[] };
  recommendation: { grade: string; label: string; reason: string; best: string; weakest: string; drop_reason: string; edit_advice: string };
}

export function reviewMaterial(input: { text: string; source_url: string; created?: number; models?: string[]; source_type?: StorySource; from_idea?: boolean }): Promise<MaterialReview> {
  return request('/api/arena/review', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input),
  });
}

export function runArena(text: string, models: string[], sourceUrl?: string,
  options?: { review_id?: string; source_type: StorySource; profile: string; note: string; from_idea: boolean; source_origin?: string }): Promise<{ ok: boolean; dir_name: string; models: string[] }> {
  return request('/api/arena/run', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, models, source_url: sourceUrl || '', ...options }),
  });
}

export function fetchArenaStatus(dirName: string): Promise<ArenaStatusResp> {
  return request(`/api/arena/status/${encodeURIComponent(dirName)}`);
}

export function pickArenaCandidate(
  dirName: string,
  index: number,
  opts?: { platform?: 'douyin' | 'xiaohongshu'; skip_structure_gate?: boolean; candidate_id?: string },
): Promise<{ ok: boolean; returncode: number; dir_name: string; output: string }> {
  return request('/api/arena/pick', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      dir_name: dirName,
      index,
      platform: opts?.platform || 'douyin',
      candidate_id: opts?.candidate_id,
      skip_structure_gate: opts?.skip_structure_gate === true,
    }),
  });
}

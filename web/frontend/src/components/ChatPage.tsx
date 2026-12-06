import { useState, useRef, useEffect, useCallback } from 'react';
import MessageBubble from './MessageBubble';
import QuestionCards from './QuestionCards';
import BrushEntry from './BrushEntry';
import RunRecovery from './RunRecovery';
import ModelPicker from './ModelPicker';
import type { ChatSession, ChatMessage, StreamState, ThinkStep, BreakdownMeta } from '../lib/store';
import {
  uploadFiles,
  adoptOversize,
  readLink,
  fetchDouyinCliStatus,
  beginDouyinCliLogin,
  completeDouyinCliLogin,
  createIdea,
} from '../lib/api';
import type {
  UploadedFile,
  ModelOption,
  DouyinCliStatus,
  DouyinCliLoginResp,
  LinkReadResult,
} from '../lib/api';
import {
  extractUrl,
  isDouyinUrl,
  isVideoFile,
  deriveBreakdownTitle,
  buildBreakdownAgentPrompt,
} from '../lib/breakdown';
import { IconArrowUp, IconStop, IconPlus, IconFile, IconCheck, IconFire } from './icons';

interface ChatPageProps {
  apiDirect: boolean;
  persona?: string;
  session: ChatSession;
  stream?: StreamState;          // 进行中的流式态（来自 App，切页也不丢）
  breakdownMode?: boolean;
  onBreakdownModeChange?: (on: boolean) => void;
  onSend: (
    displayText: string,
    attachments?: UploadedFile[],
    agentText?: string,
    breakdownMeta?: BreakdownMeta,
  ) => void;
  onStop: () => void;
  onWarm?: () => void;
  onResend: (
    userIndex: number,
    displayText: string,
    attachments?: UploadedFile[],
    legacyAgentText?: string,
  ) => void; // 重试：仅对最后一轮
  onQuestionAnswered?: (questionId: string) => void;   // 某道问答题提交成功（App 记录答过，重放不再出现）
  // ---- 模型下拉（本机补丁）：值由 App 持有，选中即写后端 .env，重启不丢 ----
  model?: string;
  onModelChange?: (modelId: string) => void;
  onQuestionClosed?: (id: string, status: string) => void;
}

type StreamProgressFields = {
  startedAt?: number;
  thinkingTotal?: number;
  lastChunkAt?: number;
  progress?: string;
  steps?: ThinkStep[];
};
type StreamStateWithProgress = StreamState & StreamProgressFields;

// 空态推荐（贴合 Easel 社媒创作场景）
const SUGGESTIONS = [
  { icon: '🔥', title: '蹭个热点', prompt: '看看现在微博和抖音有什么热搜，挑几个适合我做二创的选题' },
  { icon: '✍️', title: '写小红书文案', prompt: '帮我写一条小红书种草文案，主题先问我' },
  { icon: '🎴', title: '做金句卡片', prompt: '把一句走心的话做成一张适合发朋友圈的金句卡片' },
  { icon: '🎬', title: '口播脚本', prompt: '帮我写一条 60 秒的口播短视频脚本，主题先问我' },
];

function greeting(): string {
  const h = new Date().getHours();
  const g = h < 6 ? '夜深了' : h < 12 ? '上午好' : h < 14 ? '中午好' : h < 18 ? '下午好' : '晚上好';
  return `${g}，想创作点什么？`;
}

const ATTACHMENT_MARKER = '【附件素材】';

function legacyAgentTextFor(msg: ChatMessage, newText: string): string | undefined {
  if (msg.attachments?.length) return undefined;
  const src = msg.agentContent;
  if (!src) return undefined;
  const at = src.indexOf(ATTACHMENT_MARKER);
  if (at < 0) return undefined;
  const block = src.slice(at).trim();
  return block ? `${newText}\n\n${block}` : undefined;
}

type ChatComposerProps = Pick<
  ChatPageProps,
  'apiDirect' | 'persona' | 'onSend' | 'onStop' | 'onWarm' | 'model' | 'onModelChange' | 'breakdownMode' | 'onBreakdownModeChange'
> & {
  sessionId: string;
  hero: boolean;
  isStreaming: boolean;
  attachments: UploadedFile[];
  uploading: boolean;
  dragOver: boolean;
  notice: string;
  maxMb: number;
  onNotice: (msg: string) => void;
  onUpload: (files: FileList) => void;
  onRemoveAttachment: (path: string) => void;
  onClearAttachments: () => void;
};

// Keep draft updates local so typing never re-renders the message history.
function ChatComposer({
  apiDirect, persona, sessionId, hero, isStreaming, attachments, uploading, dragOver, notice, maxMb,
  onNotice, onSend, onStop, onWarm, model, onModelChange, breakdownMode = false, onBreakdownModeChange,
  onUpload, onRemoveAttachment, onClearAttachments,
}: ChatComposerProps) {
  const [input, setInput] = useState('');
  const [currentModel, setCurrentModel] = useState<ModelOption | null>(null);
  const [cliStatus, setCliStatus] = useState<DouyinCliStatus | null>(null);
  const [cliBusy, setCliBusy] = useState(false);
  const [qrInfo, setQrInfo] = useState<DouyinCliLoginResp | null>(null);
  const [withStats, setWithStats] = useState(true);
  const [watchVideo, setWatchVideo] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [prepStatus, setPrepStatus] = useState('');
  const [prepWarn, setPrepWarn] = useState('');

  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const isComposingRef = useRef(false);
  const firstInputWarmRef = useRef(false);

  const refreshCliStatus = useCallback(async () => {
    try {
      const st = await fetchDouyinCliStatus();
      setCliStatus(st);
      if (st.logged_in) setQrInfo(null);
      return st;
    } catch {
      return null;
    }
  }, []);

  useEffect(() => {
    if (breakdownMode) {
      setPrepWarn('');
      void refreshCliStatus();
    } else {
      setQrInfo(null);
      setPrepWarn('');
    }
  }, [breakdownMode, refreshCliStatus]);

  const hasLocalVideo = attachments.some((a) => isVideoFile(a.name));
  const wantsVideo = (breakdownMode && watchVideo) || hasLocalVideo;
  const unsupportedVideo = Boolean(wantsVideo && currentModel && !currentModel.supportsVideo);

  const onPaste = (e: React.ClipboardEvent) => {
    if (e.clipboardData.files?.length) { e.preventDefault(); onUpload(e.clipboardData.files); }
  };

  useEffect(() => {
    const el = textareaRef.current;
    if (el) {
      el.style.height = 'auto';
      el.style.height = Math.min(el.scrollHeight, 180) + 'px';
    }
  }, [input, hero]);

  const handleStartQrLogin = async () => {
    setCliBusy(true);
    setPrepWarn('');
    try {
      const res = await beginDouyinCliLogin();
      if (res.logged_in || res.status === 'success') {
        await refreshCliStatus();
        setQrInfo(null);
        onNotice('抖音官方 CLI 已登录');
      } else if (res.ok && (res.has_qr || res.verification_url)) {
        setQrInfo(res);
      } else {
        setPrepWarn(res.error || '发起抖音官方 CLI 登录失败');
      }
    } catch (e) {
      setPrepWarn(e instanceof Error ? e.message : '发起扫码登录失败');
    } finally {
      setCliBusy(false);
    }
  };

  const handleCompleteQrLogin = async () => {
    setCliBusy(true);
    setPrepWarn('');
    try {
      const res = await completeDouyinCliLogin();
      if (res.logged_in) {
        await refreshCliStatus();
        setQrInfo(null);
        onNotice('抖音官方 CLI 扫码登录成功，现在可 2 秒免费提取口播');
      } else {
        setPrepWarn(res.error || '还未检测到扫码确认，请用抖音扫一扫后点「我已扫码确认」');
      }
    } catch (e) {
      setPrepWarn(e instanceof Error ? e.message : '确认登录状态失败');
    } finally {
      setCliBusy(false);
    }
  };

  const handleSend = async () => {
    const trimmed = input.trim();
    if ((!trimmed && attachments.length === 0) || isStreaming || uploading || preparing) return;

    // 只要要看视频（无论是勾选直接看原片，还是拖入了本地 MP4），就校验当前聊天框选中的模型是否支持看视频
    if (wantsVideo && currentModel && !currentModel.supportsVideo) {
      setPrepWarn(
        `当前模型「${currentModel.label}」不支持直接看视频，请在左下角切换支持看视频的模型`
        + (breakdownMode && watchVideo ? '，或取消勾选「直接看原片画面」改用口播文字稿拆解。' : '。'),
      );
      return;
    }

    if (!breakdownMode) {
      onSend(trimmed, attachments);
      setInput('');
      onClearAttachments();
      return;
    }

    setPrepWarn('');
    const url = extractUrl(trimmed);
    const extraText = url ? trimmed.replace(url, '').trim() : trimmed;
    let linkData: LinkReadResult | null = null;
    const finalAttachments = [...attachments];

    if (url && extraText.length < 400) {
      setPreparing(true);
      setPrepStatus(
        watchVideo
          ? '正在取口播、补数据热评并保存小体积原片给当前模型…'
          : withStats
            ? '正在取口播并补赞评热评（优先官方 CLI，受限时自动切本地转写）…'
            : '正在读取口播（优先抖音官方 CLI，受限时自动切本地语音转写）…',
      );
      try {
        linkData = await readLink(url, {
          asr: true,
          preferCli: true,
          withStats,
          comments: withStats ? 20 : 0,
          keepVideo: watchVideo,
          sessionId,
        });
      } catch (e) {
        linkData = {
          ok: false,
          url,
          error: e instanceof Error ? e.message : '读取链接失败',
        };
      } finally {
        setPreparing(false);
        setPrepStatus('');
      }

      if (linkData.cli_auth_required) {
        void refreshCliStatus();
      }
      // 第一步：抖音官方 CLI 未登录且未拿到口播时，直接提示官方登录并停在输入框，不浪费轮次
      if (isDouyinUrl(url) && linkData.cli_auth_required && !linkData.transcript) {
        setPrepWarn('抖音官方 CLI 未登录或授权已过期，请先点上方「扫码登录」；若要跳过登录直接走本地转写，请勾选「补赞评与热评」。');
        return;
      }
      if (linkData.cli_auth_required && linkData.transcript) {
        onNotice('官方 CLI 未登录，本次已走本地转录兜底；建议扫码登录提速到 2 秒');
      }
      if (!linkData.ok && !hasLocalVideo && !extraText) {
        setPrepWarn(linkData.error || '未能从链接读取到视频信息，请检查链接或直接粘贴文案');
        return;
      }
      const videoAtt = linkData.video_attachment;
      if (videoAtt && !finalAttachments.some((a) => a.path === videoAtt.path)) {
        finalAttachments.push(videoAtt);
      }
    }

    const agentPrompt = buildBreakdownAgentPrompt(trimmed, persona || '', linkData, {
      watchVideo,
      hasLocalVideo,
    });
    const meta: BreakdownMeta = {
      title: linkData?.title,
      url: linkData?.url || url || undefined,
      author: linkData?.author,
      duration: linkData?.duration,
      stats: linkData?.stats,
      transcript: linkData?.transcript,
      transcriptSource: linkData?.transcript_source,
      commentsCount: linkData?.comments?.length,
      watchVideo: watchVideo || hasLocalVideo,
    };

    onSend(trimmed || '请拆解这个视频', finalAttachments, agentPrompt, meta);
    setInput('');
    onClearAttachments();
    onBreakdownModeChange?.(false);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (isComposingRef.current || e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229) return;
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      void handleSend();
    }
  };

  const inputBox = (
    <div className={`composer ${hero ? 'composer-hero' : ''} ${dragOver ? 'composer-drag' : ''}`}>
      {notice && <div className="composer-notice" role="status"><IconCheck size={13} />{notice}</div>}

      {breakdownMode && !apiDirect && (
        <div className="breakdown-bar">
          <div className="breakdown-bar-row">
            <span className="breakdown-bar-title"><IconFire size={13} /> 爆款拆解模式</span>
            {cliStatus?.installed ? (
              cliStatus.logged_in ? (
                <span className="breakdown-cli-badge is-ok">官方 CLI 已登录（优先直出，受限时自动本地转写）</span>
              ) : (
                <>
                  <span className="breakdown-cli-badge is-warn">官方 CLI 未登录</span>
                  <button type="button" className="btn btn-sm" disabled={cliBusy || preparing}
                    onClick={() => void handleStartQrLogin()}>
                    {cliBusy ? '获取中…' : '扫码登录'}
                  </button>
                </>
              )
            ) : (
              <span className="breakdown-cli-badge">官方 CLI 未检测（走本地转录）</span>
            )}
            <button type="button" className="breakdown-close" title="退出拆解模式"
              onClick={() => onBreakdownModeChange?.(false)}>×</button>
          </div>

          <div className="breakdown-bar-opts">
            <label className="breakdown-opt">
              <input type="checkbox" checked={withStats} disabled={preparing}
                onChange={(e) => setWithStats(e.target.checked)} />
              <span>补赞评与热评（TikHub）</span>
            </label>
            <label className="breakdown-opt">
              <input type="checkbox" checked={watchVideo} disabled={preparing}
                onChange={(e) => setWatchVideo(e.target.checked)} />
              <span>直接看原片画面</span>
            </label>
          </div>

          {qrInfo && (
            <div className="breakdown-qr-card">
              {qrInfo.qr_url && <img src={qrInfo.qr_url} alt="抖音官方 CLI 登录二维码" className="breakdown-qr-img" />}
              <div className="breakdown-qr-info">
                <div className="breakdown-qr-tip">请用手机抖音「扫一扫」扫码授权，扫完后点确认：</div>
                {!qrInfo.qr_url && qrInfo.verification_url && (
                  <a href={qrInfo.verification_url} target="_blank" rel="noreferrer">打开授权页</a>
                )}
                <div style={{ display: 'flex', gap: 6, marginTop: 6 }}>
                  <button type="button" className="btn btn-primary btn-sm" disabled={cliBusy}
                    onClick={() => void handleCompleteQrLogin()}>
                    {cliBusy ? '核对中…' : '我已扫码确认'}
                  </button>
                  <button type="button" className="btn btn-ghost btn-sm" onClick={() => setQrInfo(null)}>取消</button>
                </div>
              </div>
            </div>
          )}

          {unsupportedVideo && currentModel && (
            <div className="breakdown-warn">
              当前模型「{currentModel.label}」不支持直接看视频，请在左下角切换支持看视频的模型，或取消「直接看原片画面」。
            </div>
          )}

          {preparing && (
            <div className="breakdown-prep">
              <div className="spinner" /><span>{prepStatus || '正在提取视频内容…'}</span>
            </div>
          )}
        </div>
      )}

      {!breakdownMode && unsupportedVideo && currentModel && (
        <div className="breakdown-warn" style={{ marginBottom: 8 }}>
          当前模型「{currentModel.label}」不支持直接看附件视频，请在左下角切换支持看视频的模型，或移除视频附件。
        </div>
      )}

      {prepWarn && <div className="breakdown-warn" style={{ marginBottom: 8 }}>{prepWarn}</div>}

      {attachments.length > 0 && (
        <div className="composer-attachments">
          {attachments.map((a) => (
            <span key={a.path} className="attach-chip" title={a.path}>
              <IconFile size={12} /> <span className="attach-name">{a.name}</span>
              <button className="attach-x" onClick={() => onRemoveAttachment(a.path)} title="移除">×</button>
            </span>
          ))}
        </div>
      )}
      <div className="composer-top">
        {apiDirect ? <span className="composer-hint">API 直连 · 文字与附件分析</span>
          : <BrushEntry onPick={(t) => { setInput(t); requestAnimationFrame(() => textareaRef.current?.focus()); }} />}
        <textarea
          ref={textareaRef}
          className="chat-input"
          placeholder={
            dragOver
              ? '松手上传素材…'
              : breakdownMode
                ? '粘贴抖音/YouTube链接、分享文案或爆款原文，发送后拆透并可直接继续创作…'
                : hero
                  ? '把你的想法告诉我，选题 / 文案 / 卡片 / 视频 / 发布都行…（可拖入图片/文档当素材）'
                  : '发消息…（Enter 发送，Shift+Enter 换行，可拖入/粘贴素材）'
          }
          value={input}
          onFocus={() => onWarm?.()}
          onChange={(e) => {
            if (!firstInputWarmRef.current) {
              firstInputWarmRef.current = true;
              onWarm?.();
            }
            setInput(e.target.value);
          }}
          onCompositionStart={() => { isComposingRef.current = true; }}
          onCompositionEnd={() => { isComposingRef.current = false; }}
          onBlur={() => { isComposingRef.current = false; }}
          onKeyDown={handleKeyDown}
          onPaste={onPaste}
          rows={1}
          autoFocus={hero}
        />
      </div>
      <input ref={fileInputRef} type="file" multiple hidden
        onChange={(e) => { if (e.target.files) onUpload(e.target.files); e.target.value = ''; }} />
      <div className="composer-bar">
        <div className="composer-bar-left">
          <button className="composer-attach-btn" onClick={() => fileInputRef.current?.click()}
            disabled={isStreaming || uploading || preparing}
            title={`添加素材（图片/视频/文档）；超过 ${maxMb}MB 的大文件将自动存为本地素材（不走上传）`}>
            <IconPlus size={15} /> {uploading ? '上传中…' : '素材'}
          </button>
          {!apiDirect && onBreakdownModeChange && (
            <button
              type="button"
              className={`composer-mode-btn ${breakdownMode ? 'active' : ''}`}
              disabled={isStreaming || uploading || preparing}
              onClick={() => onBreakdownModeChange(!breakdownMode)}
              title="贴链接/分享文案自动取口播并拆解爆款，拆完直接在当前对话继续创作"
            >
              <IconFire size={14} /> 爆款拆解
            </button>
          )}
          {onModelChange && (
            <ModelPicker
              value={model || ''}
              onChange={onModelChange}
              onCurrentModelChange={setCurrentModel}
              disabled={isStreaming || uploading || preparing}
            />
          )}
        </div>
        <div className="composer-bar-right">
          <span className="composer-hint">
            {preparing ? '提取视频中…' : isStreaming ? '生成中…' : 'Enter 发送 · Shift+Enter 换行'}
          </span>
          {isStreaming ? (
            <button className="send-btn" onClick={onStop} title="停止生成"><IconStop size={15} /></button>
          ) : (
            <button className="send-btn" onClick={() => void handleSend()}
              disabled={(!input.trim() && !attachments.length) || uploading || preparing}
              title={breakdownMode ? '开始拆解' : '发送'}>
              <IconArrowUp size={17} />
            </button>
          )}
        </div>
      </div>
    </div>
  );

  // ---- 空态：居中欢迎页 ----
  if (hero) {
    return (
      <div className="chat-hero">
        <div className="chat-hero-brand">
          <img src="./static/easel-icon-transparent.png" alt="" />
          <span>Easel</span>
        </div>
        <h1 className="chat-hero-title">{greeting()}</h1>
        <p className="chat-hero-sub">{apiDirect ? 'API 直连：写文案、策划选题、分析附件。本机工具和自动发布未启用。'
          : '从选题到发布，一站式帮你把想法做成能发的内容。'}</p>
        {inputBox}
        <div className="suggestions">
          {SUGGESTIONS.filter((s) => !apiDirect || ['写小红书文案', '口播脚本'].includes(s.title)).map((s) => (
            <button key={s.title} className="card card-hover suggestion-card"
              onClick={() => { if (!isStreaming && !preparing) onSend(s.prompt); }}>
              <span className="suggestion-icon">{s.icon}</span>
              <span className="suggestion-body">
                <span className="suggestion-title">{s.title}</span>
                <span className="suggestion-text">{s.prompt}</span>
              </span>
            </button>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div className="chat-input-area">
      <div className="chat-input-inner">{inputBox}</div>
    </div>
  );
}

export default function ChatPage({
  apiDirect, persona, session, stream, breakdownMode, onBreakdownModeChange,
  onSend, onStop, onWarm, onResend, onQuestionAnswered, model, onModelChange, onQuestionClosed,
}: ChatPageProps) {
  const [attachments, setAttachments] = useState<UploadedFile[]>([]);
  const [uploading, setUploading] = useState(false);
  const [dragOver, setDragOver] = useState(false);
  const [notice, setNotice] = useState('');   // 回执提示（2.4s 自动消失）
  const [maxMb, setMaxMb] = useState(50);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  const isStreaming = !!stream;
  const liveStream = stream as StreamStateWithProgress | undefined;
  const isEmpty = session.messages.length === 0 && !isStreaming;

  useEffect(() => {
    fetch('/api/upload/limits').then((r) => r.json())
      .then((d) => { if (d?.max_mb) setMaxMb(d.max_mb); }).catch(() => {});
  }, []);

  useEffect(() => {
    if (!notice) return undefined;
    const t = setTimeout(() => setNotice(''), 2600);
    return () => clearTimeout(t);
  }, [notice]);

  const doUpload = async (fs: FileList | File[]) => {
    const arr = Array.from(fs);
    if (!arr.length) return;
    const cap = maxMb * 1024 * 1024;
    const big = arr.filter((f) => f.size > cap);
    const small = arr.filter((f) => f.size <= cap);

    if (big.length) {
      setUploading(true);
      try {
        const saved = await adoptOversize(big, session.id);
        setAttachments((a) => [...a, ...saved]);
        setNotice(`已添加 ${saved.length} 个素材`);
      } catch (err) {
        alert((err as Error).message || '超限文件处理失败');
      } finally {
        setUploading(false);
      }
    }
    if (!small.length) return;
    setUploading(true);
    try {
      const saved = await uploadFiles(small, session.id);
      setAttachments((a) => [...a, ...saved]);
      setNotice(`已添加 ${saved.length} 个素材`);
    } catch (err) {
      alert((err as Error).message || '上传失败');
    } finally {
      setUploading(false);
    }
  };

  const onDragOver = (e: React.DragEvent) => {
    if (!e.dataTransfer.types?.includes('Files')) return;
    e.preventDefault(); setDragOver(true);
  };
  const onDragLeave = (e: React.DragEvent) => {
    if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragOver(false);
  };
  const onDrop = (e: React.DragEvent) => {
    e.preventDefault(); setDragOver(false);
    if (e.dataTransfer.files?.length) void doUpload(e.dataTransfer.files);
  };
  const dragProps = { onDragOver, onDragLeave, onDrop };
  const removeAttachment = (path: string) => setAttachments((a) => a.filter((x) => x.path !== path));

  useEffect(() => {
    if (!isEmpty) messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [session.messages, stream?.content, stream?.thinking, stream?.activity, stream?.stillWorking, isEmpty]);

  const handleEditSave = (index: number, msg: ChatMessage, text: string): boolean => {
    if (isStreaming) return false;
    const dropped = session.messages.length - index - 1;
    if (dropped > 0 && !window.confirm(
      `这条消息之后还有 ${dropped} 条对话记录，保存后会连同它们一起丢弃，并从这条重新生成。确定继续？`,
    )) return false;
    onResend(index, text, msg.attachments, legacyAgentTextFor(msg, text));
    return true;
  };

  const displayMessages: ChatMessage[] = [...session.messages];
  if (isStreaming) displayMessages.push({ role: 'assistant', content: stream!.content || '' });

  return (
    <div className="chat-page" {...dragProps}>
      {!isEmpty && <div className="chat-messages">
        <div className="chat-thread">
          {displayMessages.map((msg, i) => {
            const isLast = i === displayMessages.length - 1;
            const live = isStreaming && isLast && msg.role === 'assistant';
            const isFinal = !live && i < session.messages.length;
            let actions;
            if (isFinal) {
              const copy = () => navigator.clipboard?.writeText(msg.content);
              const isLastFinal = i === session.messages.length - 1;
              if (msg.role === 'user') {
                actions = {
                  onCopy: copy,
                  onRetry: isLastFinal
                    ? () => onResend(i, msg.content, msg.attachments, msg.agentContent)
                    : undefined,
                  onEditSave: (text: string) => handleEditSave(i, msg, text),
                  canModify: !isStreaming,
                };
              } else {
                const pi = i - 1;
                const prevUser = pi >= 0 && session.messages[pi]?.role === 'user' ? session.messages[pi] : null;
                const isBreakdownReply = Boolean(
                  prevUser?.breakdownMeta || /1\.\s*\*\*一句话概括\*\*/.test(msg.content),
                );
                actions = {
                  onCopy: copy,
                  onRetry: (isLastFinal && prevUser)
                    ? () => onResend(pi, prevUser.content, prevUser.attachments, prevUser.agentContent)
                    : undefined,
                  onSaveIdea: isBreakdownReply
                    ? () => {
                        const title = deriveBreakdownTitle(prevUser?.breakdownMeta, msg.content, prevUser?.content || '');
                        void createIdea({
                          title: `拆解模板：${title}`,
                          note: msg.content,
                          source: '爆款拆解',
                          status: 'pending',
                          url: prevUser?.breakdownMeta?.url,
                          stats: prevUser?.breakdownMeta?.stats,
                        }).then(() => setNotice('已存入选题库'))
                          .catch((err) => alert((err as Error).message || '存入选题库失败'));
                      }
                    : undefined,
                  canModify: !isStreaming,
                };
              }
            }
            return (
              <div key={`${i}-${msg.role}`}>
              <MessageBubble
                key={`${i}-${msg.role}`}
                message={msg}
                isStreaming={live}
                thinking={live ? stream!.thinking : ''}
                progress={live ? liveStream?.progress : undefined}
                steps={live ? liveStream?.steps : undefined}
                activity={live ? stream!.activity : ''}
                stillWorking={live ? stream!.stillWorking : ''}
                startedAt={live ? liveStream?.startedAt : undefined}
                thinkingTotal={live ? liveStream?.thinkingTotal : undefined}
                lastChunkAt={live ? liveStream?.lastChunkAt : undefined}
                actions={actions}
              />
              {!live && msg.questions && <QuestionCards questions={msg.questions} onDone={onQuestionAnswered} onClosed={onQuestionClosed} />}
              </div>
            );
          })}
          {isStreaming && (stream!.questions?.length ?? 0) > 0 && (
            <QuestionCards questions={stream!.questions || []} onDone={(qid) => onQuestionAnswered?.(qid)} onClosed={onQuestionClosed} />
          )}
          {session.pendingTurnId && <RunRecovery key={session.pendingTurnId} turnId={session.pendingTurnId} />}
          <div ref={messagesEndRef} />
        </div>
      </div>}

      <ChatComposer
        apiDirect={apiDirect}
        persona={persona}
        sessionId={session.id}
        hero={isEmpty}
        isStreaming={isStreaming}
        attachments={attachments}
        uploading={uploading}
        dragOver={dragOver}
        notice={notice}
        maxMb={maxMb}
        onNotice={setNotice}
        onSend={onSend}
        onStop={onStop}
        onWarm={onWarm}
        model={model}
        onModelChange={onModelChange}
        breakdownMode={breakdownMode}
        onBreakdownModeChange={onBreakdownModeChange}
        onUpload={doUpload}
        onRemoveAttachment={removeAttachment}
        onClearAttachments={() => setAttachments([])}
      />
    </div>
  );
}

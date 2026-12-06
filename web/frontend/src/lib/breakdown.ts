import type { LinkReadResult } from './api';
import type { BreakdownMeta } from './store';

export function extractUrl(raw: string): string {
  const m = raw.match(/https?:\/\/[^\s<>"']+/i);
  return m ? m[0].replace(/[，。！？；：、,.!?;:)\]}）】》]+$/g, '') : '';
}

export function isDouyinUrl(url: string): boolean {
  if (!url) return false;
  try {
    const h = new URL(url).hostname.toLowerCase();
    return h === 'douyin.com' || h.endsWith('.douyin.com') || h === 'iesdouyin.com' || h.endsWith('.iesdouyin.com');
  } catch {
    return false;
  }
}

export function isVideoFile(name: string): boolean {
  return /\.(mp4|mov|webm|m4v|mkv)$/i.test(name || '');
}

export function fmtNum(n?: number | null): string {
  if (typeof n !== 'number' || Number.isNaN(n)) return '—';
  if (Math.abs(n) >= 10000) return `${(n / 10000).toFixed(1).replace(/\.0$/, '')}万`;
  return String(n);
}

export function fmtDur(sec?: number): string {
  if (typeof sec !== 'number' || !Number.isFinite(sec) || sec <= 0) return '';
  const total = Math.round(sec);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return m > 0 ? `${m}分${String(s).padStart(2, '0')}秒` : `${s}秒`;
}

export function deriveBreakdownTitle(
  meta: BreakdownMeta | undefined,
  replyText: string,
  rawUserText: string,
): string {
  const linkTitle = (meta?.title || '').trim();
  if (linkTitle && !/^抖音视频\s+\d+$/.test(linkTitle)) {
    return linkTitle.slice(0, 40);
  }
  for (const rawLine of (replyText || '').split('\n')) {
    const line = rawLine.replace(/^[#>*\-\d.\s]+/, '').replace(/\*\*/g, '').trim();
    if (!line || line.startsWith('【技能】') || line === '---' || line.startsWith('〔下一步〕')) continue;
    if (/^(一句话概括|数据说明)/.test(line)) continue;
    return line.slice(0, 40);
  }
  const cleanedInput = (rawUserText || '')
    .replace(/https?:\/\/\S+/gi, ' ')
    .replace(/^\d+(\.\d+)?\s*复制打开抖音[，,\s]*(看看)?/, '')
    .replace(/\s+/g, ' ')
    .trim();
  return (cleanedInput || '爆款拆解模板').slice(0, 40);
}

export function buildBreakdownAgentPrompt(
  rawInput: string,
  persona: string,
  linkData: LinkReadResult | null,
  opts: { watchVideo: boolean; hasLocalVideo: boolean },
): string {
  const watchMode = opts.watchVideo || opts.hasLocalVideo;
  const lines: string[] = [
    '你是爆款内容拆解专家。请结合以下素材，用中文分 6 点深度拆解：',
    '1. **一句话概括**',
    '2. **钩子拆解**：开头为什么抓人（若已附带视频文件，重点分析前 3 秒画面、字幕花字、镜头语言与动作神态）',
    '3. **结构套路**：分段/节奏/信息编排（若已附带视频文件，补充镜头切换与剪辑节奏）',
    '4. **为什么会火**：情绪/共鸣/实用/争议点',
    '5. **可复制模板**：把套路抽象成能直接套用的结构框架',
    `6. **借这个套路${persona ? `、结合我的画像「${persona}」` : ''}可做的 3 个选题**`,
    '',
  ];

  if (watchMode) {
    lines.push('【看片指令（已启用原片画面拆解）】');
    lines.push('本轮附件清单里包含待拆解的视频文件（MP4/视频）。请直接读取并观看该视频原片的画面构图、人物表情动作、屏幕花字字幕、运镜剪辑节奏与声音情绪，并与下方文字数据交叉印证做拆解；不要说“我看不到视频”，也不要再重复调用 dbs-video-extract。');
    lines.push('');
  }

  if (linkData?.ok) {
    lines.push('【已自动提取的原视频/原内容信息】');
    if (linkData.title) lines.push(`- 标题：${linkData.title}`);
    if (linkData.author) lines.push(`- 作者：${linkData.author}`);
    if (linkData.kind) lines.push(`- 平台类型：${linkData.kind}`);
    if (linkData.duration) lines.push(`- 时长：${fmtDur(linkData.duration)}`);
    if (linkData.published) lines.push(`- 发布时间：${linkData.published.slice(0, 10)}`);
    if (linkData.tags?.length) lines.push(`- 标签：${linkData.tags.map((t) => `#${t}`).join(' ')}`);
    if (linkData.stats) {
      const s = linkData.stats;
      const statBits = [
        s.views != null ? `播放 ${fmtNum(s.views)}` : '',
        s.likes != null ? `点赞 ${fmtNum(s.likes)}` : '',
        s.comments != null ? `评论 ${fmtNum(s.comments)}` : '',
        s.collects != null ? `收藏 ${fmtNum(s.collects)}` : '',
        s.shares != null ? `转发 ${fmtNum(s.shares)}` : '',
      ].filter(Boolean);
      if (statBits.length) lines.push(`- 互动数据：${statBits.join(' ｜ ')}`);
    }
    if (linkData.desc && linkData.desc !== linkData.title) {
      lines.push(`- 文案/简介：${linkData.desc}`);
    }
    if (linkData.transcript) {
      const srcNote = linkData.transcript_source === 'douyin-open-cli'
        ? '已由抖音官方 CLI 免费获取'
        : '已由本机 faster-whisper 自动免费转录';
      lines.push('');
      lines.push(`【视频口播文字稿（${srcNote}；请直接用于拆解，无需再调用 dbs-video-extract 或要求开通轻抖）】`);
      lines.push(linkData.transcript.slice(0, 7500));
      lines.push('【口播文字稿结束】');
    } else if (!watchMode) {
      const warn = linkData.warnings?.length ? `（说明：${linkData.warnings.join('；')}）` : '';
      lines.push(`- 口播文字稿状态：未获取到逐字口播${warn}。请基于已有标题、文案描述与真实评论客观拆解，不要编造未核实的原片台词。`);
    }
    if (linkData.comments?.length) {
      lines.push('');
      lines.push(`【高赞热评 Top ${Math.min(15, linkData.comments.length)}】`);
      for (const c of linkData.comments.slice(0, 15)) {
        lines.push(`- [赞 ${fmtNum(c.likes)} · 回复 ${fmtNum(c.replies)}] ${c.text}`);
      }
    }
    lines.push('');
    lines.push(`用户原始输入：\n${rawInput}`);
  } else {
    if (linkData && !linkData.ok) {
      lines.push(`（提示：已尝试读取该链接但未能自动抓取：${linkData.error || '未知原因'}；如仍需补充视频或文案请提示用户，不要凭空编造。）`);
      lines.push('');
    }
    lines.push(`待拆解内容：\n${rawInput || '（请基于附件视频文件完成拆解）'}`);
  }
  return lines.join('\n');
}

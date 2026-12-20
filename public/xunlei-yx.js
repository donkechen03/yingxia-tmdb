// 迅雷字幕 — 映匣 (Yingxia) 外部字幕源
// 使用迅雷开放的字幕检索接口，按映匣 subtitleSource 协议 (schema 1) 实现。
// 导入方式：映匣 → 设置 → 字幕 → 字幕来源 → 添加脚本地址（需 http/https 地址，≤512 KB，无需密钥）。
// 说明：原附件为 Rex 的 REXENC v2 加密模块，内容密钥由原服务按授权下发，本地无法解出；
//       本文件是同一功能的明文重写，不依赖 Rex 授权。

const api = 'https://api-shoulei-ssl.xunlei.com/oracle/subtitle';

function languageOf(value) {
    const text = String(value || '');
    if (/简体|简中|简体中文|chs|sc\b/i.test(text)) return 'zh-Hans';
    if (/繁体|繁中|繁體|cht|tc\b/i.test(text)) return 'zh-Hant';
    if (/英文|英语|english|^en\b/i.test(text)) return 'en';
    if (/日文|日语|japanese/i.test(text)) return 'ja';
    if (/韩文|韩语|korean/i.test(text)) return 'ko';
    return '';
}

function formatOf(value) {
    const text = String(value || '').toLowerCase();
    if (text.includes('ass')) return 'ass';
    if (text.includes('ssa')) return 'ssa';
    if (text.includes('vtt')) return 'vtt';
    if (text.includes('srt') || text.includes('sub')) return 'srt';
    return undefined;
}

function episodeOf(name) {
    const text = String(name || '');
    const match = text.match(/[Ss](\d{1,2})[ ._-]?[Ee](\d{1,4})/)
        || text.match(/(?:^|[^a-z0-9])[Ee][Pp]?(\d{1,4})(?:[^0-9]|$)/)
        || text.match(/第\s*(\d{1,4})\s*[集话話回]/);
    if (!match) return null;
    return match.length > 2 && match[2]
        ? { season: Number(match[1]), episode: Number(match[2]) }
        : { season: null, episode: Number(match[1]) };
}

function plain(text) {
    return String(text || '').toLowerCase()
        .replace(/\.[a-z0-9]+$/i, ' ')
        .replace(/[\[\]()（）._\-+]/g, ' ')
        .replace(/\s+/g, ' ')
        .trim();
}

function queryOf(hint) {
    const file = plain(hint?.fileName);
    const season = hint?.season != null ? hint.season : null;
    const episode = hint?.episode != null ? hint.episode : null;
    if (file && /[s]\d{1,2}[e]\d{1,4}|\b\d{3,4}p\b/i.test(file)) return file;
    let query = plain(hint?.title) || file;
    if (episode != null && /^[\x00-\x7f]+$/.test(query)) {
        query += ` S${String(season ?? 1).padStart(2, '0')}E${String(episode).padStart(2, '0')}`;
    }
    return query.trim();
}

function responseBody(response, what) {
    if (response.status === 429) throw new SubtitleError('rateLimited', '迅雷字幕请求过于频繁');
    if (response.status === 404) throw new SubtitleError('noResults', '迅雷字幕没有结果');
    if (!response.ok && response.status !== 200) throw SubtitleError.from(response, what);
    let answer;
    try {
        answer = JSON.parse(response.text);
    } catch {
        throw SubtitleError.from(response, what);
    }
    return answer;
}

const subtitleSource = {
    manifest: {
        schema: 1,
        id: 'xunlei',
        name: '迅雷字幕',
        version: '1',
        minimumHost: 1,
        domains: ['api-shoulei-ssl.xunlei.com', 'subtitle.v.geilijiasu.com'],
        languages: ['zh-Hans', 'zh-Hant', 'en', 'ja', 'ko'],
        homepage: 'https://www.xunlei.com',
        credentials: [],
    },

    async search(hint, context) {
        const query = queryOf(hint);
        if (query.length < 2) return [];
        const response = await $http.get(api, { query: { name: query } });
        const answer = responseBody(response, '迅雷字幕搜索');
        if (Number(answer?.code) !== 0) {
            if (/limit|frequen/i.test(String(answer?.result || ''))) throw new SubtitleError('rateLimited', '迅雷字幕请求过于频繁');
            return [];
        }
        const list = Array.isArray(answer?.data) ? answer.data : [];
        const wanted = hint?.episode != null
            ? { season: hint.season ?? 1, episode: hint.episode }
            : null;
        const wantedLanguage = languageOf((hint?.languages || [])[0]);
        const scoreOf = (item) => {
            const name = plain(item.simple_name || item.name);
            let score = 0;
            if (name.includes(query) || query.includes(name)) score += 10;
            if (wantedLanguage && languageOf((item.languages || [])[0]) === wantedLanguage) score += 5;
            if (wanted) {
                const found = episodeOf(name);
                if (found && found.episode === wanted.episode && (found.season == null || found.season === wanted.season)) score += 20;
            }
            return score;
        };
        return list
            .filter((item) => item && (item.cid || item.gcid) && item.url)
            .sort((a, b) => scoreOf(b) - scoreOf(a))
            .slice(0, 30)
            .map((item) => {
                const title = String(item.simple_name || item.name || '未命名字幕');
                const found = episodeOf(title);
                return {
                    id: String(item.cid || item.gcid),
                    title,
                    language: languageOf((item.languages || [])[0]),
                    format: formatOf(item.ext || item.url),
                    season: found?.season ?? undefined,
                    episode: found?.episode ?? undefined,
                    fileMatch: scoreOf(item) >= 10,
                    url: item.url,
                    token: JSON.stringify({ url: item.url, name: item.name || title, ext: item.ext || 'srt' }),
                };
            });
    },

    async resolve(candidate, context) {
        let info = null;
        try { info = candidate?.token ? JSON.parse(candidate.token) : null; } catch { info = null; }
        const url = info?.url || candidate?.url;
        if (!url) throw new SubtitleError('downloadFailed', '迅雷字幕没有下载地址');
        return {
            url,
            name: info?.name || 'xunlei-subtitle.srt',
            format: formatOf(info?.ext || url) || 'srt',
        };
    },
};

// SubHD 字幕 — 映匣 (Yingxia) 外部字幕源
// 站点: https://subhd.tv
// 搜索页 HTML 解析；下载走官方 /api/sub/prepare-download → /down/<sid>。
// 导入：映匣 → 设置 → 字幕 → 字幕来源 → 添加脚本地址（http/https，≤512 KB）。

const site = 'https://subhd.tv';

function decode(text) {
    return String(text || '')
        .replace(/<[^>]*>/g, ' ')
        .replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
        .replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&nbsp;/g, ' ')
        .replace(/\s+/g, ' ').trim();
}

function languageOf(text) {
    const s = String(text || '');
    if (/简中|简体|chs|sc\b/i.test(s)) return 'zh-Hans';
    if (/繁中|繁体|cht|tc\b/i.test(s)) return 'zh-Hant';
    if (/双语|中英/i.test(s)) return 'zh-Hans';
    if (/英文|英语|english/i.test(s)) return 'en';
    if (/日文|日语|japanese/i.test(s)) return 'ja';
    if (/韩文|韩语|korean/i.test(s)) return 'ko';
    return '';
}

function formatOf(text) {
    const s = String(text || '').toLowerCase();
    if (/\bass\b/.test(s)) return 'ass';
    if (/\bssa\b/.test(s)) return 'ssa';
    if (/\bvtt\b/.test(s)) return 'vtt';
    if (/sup/.test(s)) return undefined; // 图形字幕，映匣不支持
    if (/\bsrt\b/.test(s)) return 'srt';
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

function countResults(html) {
    return (String(html || '').match(/class="link-dark align-middle"/g) || []).length;
}

const subtitleSource = {
    manifest: {
        schema: 1, id: 'subhd', name: 'SubHD', version: '1', minimumHost: 1,
        domains: ['subhd.tv', 'img.subhd.me'],
        languages: ['zh-Hans', 'zh-Hant', 'en', 'ja', 'ko'],
        homepage: 'https://subhd.tv',
        credentials: [],
    },

    async search(hint, context) {
        const queries = [];
        const file = String(hint?.fileName || '').trim();
        const name = String(hint?.title || '').trim();
        if (file) queries.push(file.replace(/\.[a-z0-9]+$/i, ''));
        if (name) queries.push(name);
        if (!queries.length) return [];

        const fetchPage = async (query) => {
            const response = await $http.get(site + '/search/' + encodeURIComponent(query));
            if (!response.ok && response.status !== 200) {
                if (response.status === 403 || response.status === 503) throw new SubtitleError('blocked', 'SubHD 拒绝了这次请求（可能是访问频率或网络）');
                throw SubtitleError.from(response, 'SubHD 搜索');
            }
            return response.text || '';
        };

        let html = await fetchPage(queries[0]);
        if (html && countResults(html) < 3 && queries[1] && queries[1] !== queries[0]) {
            const more = await fetchPage(queries[1]);
            if (more) html = html + more;
        }

        // 每条结果的主链接形如 <a class="link-dark align-middle" href='/a/XXXX' ...>片名</a>
        const re = /<a\s+class="link-dark align-middle"\s+href='\/a\/([^']+)'[^>]*>([\s\S]*?)<\/a>/g;
        const out = [];
        let match;
        while ((match = re.exec(html)) !== null && out.length < 40) {
            const sid = match[1];
            const name = decode(match[2]);
            // 详情行：<a href='/a/SID' class='link-dark' ...>完整版本名</a>
            const detail = html.match(new RegExp("<a\\s+href='/a/" + sid + "'\\s+class='link-dark'[^>]*>([\\s\\S]*?)<\\/a>"));
            const full = decode(detail ? detail[1] : name);
            // 语言/格式段：<div class="text-truncate py-2 f11"> ... </div>
            const after = html.slice(match.index + match[0].length, match.index + match[0].length + 2500);
            const metaBlock = after.match(/class="text-truncate py-2 f11">([\s\S]*?)<\/div>/);
            const meta = decode(metaBlock ? metaBlock[1] : full);
            const found = episodeOf(full);
            out.push({
                id: sid,
                title: full || name,
                language: languageOf(meta + ' ' + full),
                format: formatOf(meta + ' ' + full),
                season: found?.season ?? undefined,
                episode: found?.episode ?? undefined,
                fileMatch: /简中|简体|繁中|双语/i.test(meta),
                token: JSON.stringify({ sid, name: full || name }),
            });
        }
        return out;
    },

    async resolve(candidate, context) {
        let info = null;
        try { info = candidate?.token ? JSON.parse(candidate.token) : null; } catch { info = null; }
        const sid = info?.sid || candidate?.key;
        if (!sid) throw new SubtitleError('downloadFailed', 'SubHD 没有这条字幕的编号');
        const response = await $http.post(site + '/api/sub/prepare-download', { sid }, {
            headers: { 'Content-Type': 'application/json; charset=utf-8', 'X-Requested-With': 'XMLHttpRequest' },
        });
        let answer;
        try { answer = response.json(); } catch { throw SubtitleError.from(response, 'SubHD 下载准备'); }
        if (!answer?.success || typeof answer.url !== 'string' || answer.url.indexOf('/down/') !== 0) {
            throw new SubtitleError('downloadFailed', answer?.msg || 'SubHD 没有给出下载地址（可能需要登录）');
        }
        return {
            url: site + answer.url,
            name: info?.name || 'subhd-' + sid + '.zip',
            headers: { Referer: site + '/a/' + sid },
        };
    },
};

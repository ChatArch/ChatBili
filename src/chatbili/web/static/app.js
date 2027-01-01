'use strict';
const main = document.getElementById('main');
let csrf = '', me = {}, cleanup = [], route = 0;

// ---------- helpers ----------
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key === 'class') node.className = value;
    else node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...children.flat(Infinity).filter(c => c !== null && c !== undefined && c !== false));
  return node;
}
let toastTimer;
function toast(text) {
  const box = document.getElementById('toast');
  box.textContent = text; box.classList.add('show');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => box.classList.remove('show'), 3500);
}
async function api(path, method = 'GET', body, { transaction = false } = {}) {
  const options = { method, credentials: 'same-origin', headers: {} };
  if (method !== 'GET') options.headers['x-csrf-token'] = csrf;
  if (body !== undefined) { options.headers['content-type'] = 'application/json'; options.body = JSON.stringify(body); }
  const response = await fetch(path, options);
  if (response.status === 401) {
    if (!transaction) location.href = '/auth/?next=/';
    throw new Error('请重新登录');
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const fallback = transaction ? '无法核实兑换状态。' : '操作失败，请重试';
    throw new Error(typeof data.detail === 'string' ? data.detail : fallback);
  }
  return data;
}
// Runs a button's action once at a time and reports failures.
function action(label, run, cls = '') {
  const button = el('button', { type: 'button', class: cls }, label);
  button.addEventListener('click', async () => {
    button.disabled = true;
    try { await run(button); } catch (error) { toast(error.message); } finally { button.disabled = false; }
  });
  return button;
}
function form(node, run) {
  node.addEventListener('submit', async event => {
    event.preventDefault();
    const button = node.querySelector('button:not([type=button])');
    button.disabled = true;
    try { await run(); } catch (error) { toast(error.message); } finally { button.disabled = false; }
  });
  return node;
}
const clock = s => { s = Math.round(s || 0); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, r = String(s % 60).padStart(2, '0'); return h ? `${h}:${String(m).padStart(2, '0')}:${r}` : `${m}:${r}`; };
const bytes = n => n >= 2 ** 30 ? `${(n / 2 ** 30).toFixed(1)} GB` : `${(n / 2 ** 20).toFixed(1)} MB`;
const day = t => t ? new Date(t * 1000).toLocaleDateString('zh-CN') : '';
const watchLink = (bvid, page = 1) => `#/v/${bvid}/${page}`;
const image = src => src ? el('img', { src, alt: '', loading: 'lazy', referrerpolicy: 'no-referrer' }) : '';
function poll(run, delay) {
  let live = true, timer;
  const tick = async () => { let again = true; try { again = await run(); } catch { /* retried */ } if (live && again) timer = setTimeout(tick, delay); };
  timer = setTimeout(tick, delay);
  cleanup.push(() => { live = false; clearTimeout(timer); });
}
const sameRoute = id => id === route;

// ---------- home ----------
function card(video, onDismiss, { label = '不感兴趣', page, note } = {}) {
  const resume = video.resume;
  const percent = resume && video.part_count === 1 && video.duration ? Math.min(100, resume.position / video.duration * 100) : 0;
  const bar = percent ? el('span', { class: 'bar' }) : null;
  if (bar) bar.style.width = `${percent}%`;
  const link = watchLink(video.bvid, page || (resume ? resume.page : 1));
  return el('article', { class: 'card' },
    el('a', { class: 'cover', href: link, tabindex: '-1', 'aria-hidden': 'true' }, image(video.cover),
      (video.done || video.cached) && el('span', { class: 'badge left' }, video.done ? '已看完' : '已缓存'),
      el('span', { class: 'badge' }, video.part_count > 1 ? `${video.part_count} 集` : clock(video.duration)), bar),
    el('a', { class: 'title', href: link }, video.title),
    el('div', { class: 'meta' }, el('span', { class: 'muted' }, note || `${video.owner_name} · ${day(video.published)}`),
      onDismiss && action(label, () => onDismiss(video), 'plain')));
}
const section = (title, videos, empty, extra, onDismiss) => el('section', {}, el('div', { class: 'head' }, el('h2', {}, title), extra),
  videos.length ? el('div', { class: 'grid' }, videos.map(video => card(video, onDismiss))) : el('div', { class: 'empty' }, empty));

const loadHomeView = () => { try { return localStorage.getItem('chatbili.homeView') === 'mixed' ? 'mixed' : 'grouped'; } catch { return 'grouped'; } };
const saveHomeView = value => { try { localStorage.setItem('chatbili.homeView', value); } catch { /* ignore */ } };
const filter = { topic: null, text: '', unseen: false, uploader: null, homeView: loadHomeView(), expanded: new Set(), pageLimit: {} };
function filterBar(topics, redraw) {
  const chip = (label, on, change) => { const b = el('button', { type: 'button', 'aria-pressed': String(on) }, label); b.addEventListener('click', () => { change(); redraw(); }); return b; };
  const search = el('input', { type: 'search', placeholder: '搜标题 / UP 主', 'aria-label': '筛选视频' });
  search.value = filter.text;
  search.addEventListener('input', () => { filter.text = search.value; redraw(true); });
  const interests = topics.filter(t => !t.hide);
  return el('div', { class: 'chips' }, chip('全部', filter.topic === null, () => { filter.topic = null; }),
    interests.map(t => chip(t.name, filter.topic === t.id, () => { filter.topic = filter.topic === t.id ? null : t.id; })),
    chip('未看完', filter.unseen, () => { filter.unseen = !filter.unseen; }), search, el('a', { class: 'muted', href: '#/topics' }, '主题'));
}
const passes = v => (filter.topic === null || v.topics.includes(filter.topic)) && (!filter.unseen || !v.done)
  && `${v.title} ${v.owner_name}`.toLowerCase().includes(filter.text.trim().toLowerCase());

const uploaderChar = name => (name || 'U').trim().slice(0, 1).toUpperCase();
const catalogText = (shown, u, filtering) => {
  if (!filtering && u.total && u.total > u.stored) return `${u.stored} / ${u.total}`;
  return `${shown}`;
};
function buildUploaders(data, following) {
  const map = new Map();
  for (const u of data.uploaders || []) map.set(u.id, { ...u, stored: u.stored || 0, videos: [] });
  for (const v of data.following) {
    if (!map.has(v.owner_id)) map.set(v.owner_id, { id: v.owner_id, name: v.owner_name, error: null, refreshing: false, stored: 0, total: null, complete: true, has_more: false, videos: [] });
    const entry = map.get(v.owner_id);
    if (!entry.name && v.owner_name) entry.name = v.owner_name;
    if (!entry.stored) entry.stored += 1;
  }
  for (const v of following) {
    if (map.has(v.owner_id)) map.get(v.owner_id).videos.push(v);
  }
  return [...map.values()].map(u => ({ ...u, name: u.name || `UID ${u.id}`, stored: Math.max(u.stored, u.videos.length) }));
}

function pagerFoot(key, shownCount, totalCount, step, redraw) {
  if (shownCount >= totalCount) return null;
  const left = totalCount - shownCount;
  return el('div', { class: 'more-bar' },
    el('button', { type: 'button', onclick: () => { filter.pageLimit[key] = shownCount + step; redraw(true); } }, `更多 (+${left})`),
    left > step && el('button', { type: 'button', class: 'plain', onclick: () => { filter.pageLimit[key] = totalCount; redraw(true); } }, '全部'));
}

function followingSection(data, following, filtering, none, refresh, loadMore, dismiss, redraw) {
  const uploaders = buildUploaders(data, following);
  if (filter.uploader !== null && !uploaders.some(u => u.id === filter.uploader)) filter.uploader = null;
  const setMode = mode => { filter.homeView = mode; filter.uploader = null; saveHomeView(mode); redraw(true); };
  const pickUploader = uid => { filter.uploader = uid; redraw(true); };

  const modeSwitch = uploaders.length > 0 && el('div', { class: 'seg', role: 'group', 'aria-label': '首页关注展示方式' },
    el('button', { type: 'button', 'aria-pressed': String(filter.uploader === null && filter.homeView === 'grouped'), onclick: () => setMode('grouped') }, '按 UP 主'),
    el('button', { type: 'button', 'aria-pressed': String(filter.uploader === null && filter.homeView === 'mixed'), onclick: () => setMode('mixed') }, '全部混合'));

  const head = el('div', { class: 'head' }, el('h2', {}, '关注的 UP 主'), modeSwitch,
    el('div', { class: 'row' }, [
      !data.refreshing && data.refresh_error && following.length ? el('span', { class: 'muted' }, '部分 UP 主未能更新') : null,
      data.hidden_count ? el('span', { class: 'muted' }, `屏蔽了 ${data.hidden_count} 个`) : null,
    ].filter(Boolean), refresh));

  const tabs = uploaders.length > 0 && el('div', { class: 'up-tabs', role: 'tablist', 'aria-label': '按 UP 主切换' },
    el('button', { type: 'button', role: 'tab', class: 'up-tab', 'aria-selected': String(filter.uploader === null), onclick: () => pickUploader(null) },
      el('span', { class: 'up-name' }, '全部'), el('span', { class: 'up-count' }, String(following.length))),
    uploaders.map(u => {
      const tip = u.error && !u.refreshing ? `${u.name}（${u.error}）` : (u.total && u.total > u.stored ? `${u.name} · 已收录 ${u.stored} / 共 ${u.total}` : u.name);
      const countText = u.refreshing && !u.videos.length ? '…' : (!filtering && u.total && u.total > u.stored ? `${u.videos.length}/${u.total}` : String(u.videos.length));
      return el('button', {
        type: 'button', role: 'tab', class: 'up-tab', title: tip,
        'aria-selected': String(filter.uploader === u.id), onclick: () => pickUploader(u.id),
      }, el('span', { class: 'up-dot', 'aria-hidden': 'true' }, uploaderChar(u.name)),
        el('span', { class: 'up-name' }, u.name),
        el('span', { class: 'up-count' }, countText));
    }));

  const moreBtn = (u, cls = '') => u.has_more && action(u.refreshing ? '加载中…' : '加载更早', () => loadMore(u.id), cls);

  let content;
  if (!uploaders.length && !following.length) {
    content = el('div', { class: 'empty' }, filtering ? none : !data.refreshing && data.refresh_error ? data.refresh_error : data.refreshing ? '正在读取最新视频…' : el('span', {}, '还没有内容。去 ', el('a', { class: 'link', href: '#/follows' }, '关注'), ' 添加 UP 主。'));
  } else if (filter.uploader !== null) {
    const active = uploaders.find(u => u.id === filter.uploader);
    const key = `up:${active.id}`;
    const limit = filter.pageLimit[key] || 24;
    const slice = active.videos.slice(0, limit);
    const sub = el('div', { class: 'up-banner' },
      el('span', { class: 'up-dot big', 'aria-hidden': 'true' }, uploaderChar(active.name)),
      el('div', { class: 'grow' }, el('strong', {}, active.name),
        el('span', { class: 'muted' }, ` · ${catalogText(active.videos.length, active, filtering)}${active.refreshing ? ' · 正在读取…' : active.error ? ` · ${active.error}` : ''}`)),
      el('div', { class: 'row' },
        moreBtn(active, 'primary'),
        el('a', { class: 'button', href: `https://space.bilibili.com/${active.id}`, target: '_blank', rel: 'noopener noreferrer' }, 'B 站 ↗'),
        el('button', { type: 'button', onclick: () => pickUploader(null) }, '返回')));
    const grid = active.videos.length
      ? el('div', {}, el('div', { class: 'grid' }, slice.map(v => card(v, dismiss, { note: day(v.published) }))),
        pagerFoot(key, slice.length, active.videos.length, 24, redraw),
        active.has_more && slice.length >= active.videos.length && el('div', { class: 'more-bar' }, moreBtn(active)))
      : el('div', { class: 'empty' }, filtering ? '这位 UP 主没有符合筛选条件的视频。' : active.refreshing ? '正在读取这位 UP 主的最新视频…' : active.error || '这位 UP 主暂时还没有可显示的视频。');
    content = el('div', {}, sub, grid);
  } else if (filter.homeView === 'mixed') {
    const key = 'mixed';
    const limit = filter.pageLimit[key] || 40;
    const slice = following.slice(0, limit);
    content = following.length
      ? el('div', {}, el('div', { class: 'grid' }, slice.map(v => card(v, dismiss))), pagerFoot(key, slice.length, following.length, 40, redraw))
      : el('div', { class: 'empty' }, filtering ? none : data.refreshing ? '正在读取最新视频…' : data.refresh_error || '还没有内容。');
  } else {
    const groups = filtering ? uploaders.filter(u => u.videos.length > 0) : uploaders;
    const FOLD = 4;
    content = groups.length ? el('div', { class: 'up-groups' }, groups.map(u => {
      const expanded = filtering || filter.expanded.has(u.id);
      const shown = expanded ? u.videos.slice(0, 24) : u.videos.slice(0, FOLD);
      const more = !filtering && u.videos.length > FOLD;
      return el('div', { class: 'up-group' },
        el('div', { class: 'up-group-head' },
          el('button', { type: 'button', class: 'up-group-title', onclick: () => pickUploader(u.id) },
            el('span', { class: 'up-dot', 'aria-hidden': 'true' }, uploaderChar(u.name)),
            el('strong', {}, u.name),
            el('span', { class: 'muted' }, catalogText(u.videos.length, u, filtering))),
          u.refreshing ? el('span', { class: 'muted' }, '正在更新…') : u.error ? el('span', { class: 'muted' }, u.error) : null,
          el('div', { class: 'row up-group-actions' },
            moreBtn(u, 'plain'),
            more && el('button', { type: 'button', class: 'plain', onclick: () => { if (u.videos.length > 24 && !expanded) { pickUploader(u.id); return; } if (filter.expanded.has(u.id)) filter.expanded.delete(u.id); else filter.expanded.add(u.id); redraw(true); } }, expanded ? '收起' : (u.videos.length > 24 ? `全部 (${u.videos.length})` : `展开 (${u.videos.length})`)),
            el('button', { type: 'button', class: 'plain', onclick: () => pickUploader(u.id) }, '只看'),
            el('a', { class: 'muted link', href: `https://space.bilibili.com/${u.id}`, target: '_blank', rel: 'noopener noreferrer' }, '空间 ↗'))),
        shown.length
          ? el('div', { class: 'grid' }, shown.map(v => card(v, dismiss, { note: day(v.published) })))
          : el('div', { class: 'empty' }, u.refreshing ? '正在读取最新视频…' : u.error || '暂时还没有视频。'));
    })) : el('div', { class: 'empty' }, filtering ? none : '还没有内容。');
  }
  return el('section', {}, head, tabs, content);
}

const watchFirst = () => el('span', {}, '在上方粘贴 BV 号或链接，视频就会放到这里。');
async function homePage(id) {
  const chips = el('div'), body = el('div');
  main.replaceChildren(chips, body);
  let data;
  const show = async () => {
    data = await api('/api/home');
    if (!sameRoute(id)) return false;
    if (!data.topics.some(t => t.id === filter.topic)) filter.topic = null;
    draw(chips.contains(document.activeElement));
    return data.refreshing;
  };
  const loadMore = async uploaderId => {
    await api(`/api/follows/${uploaderId}/more`, 'POST');
    toast('已开始读取更早的视频…');
    poll(show, 2000);
    await show();
  };
  const draw = keepChips => {
    if (!keepChips) chips.replaceChildren(filterBar(data.topics, draw));
    const filtering = filter.topic !== null || filter.unseen || filter.text.trim();
    const none = '没有符合筛选条件的视频。';
    const dismiss = async video => { await api(`/api/videos/${video.bvid}/dismissed`, 'PUT'); data.following = data.following.filter(v => v.bvid !== video.bvid); draw(true); };
    const refresh = action(data.refreshing ? '刷新中…' : '刷新', async () => { await api('/api/refresh', 'POST'); poll(show, 1500); });
    if (data.refreshing) refresh.setAttribute('aria-busy', 'true');
    const [going, following, saved, mine] = [data.continue, data.following, data.saved, data.mine].map(list => list.filter(passes));
    const mineMore = (data.mine_accounts || []).find(a => a.has_more);
    const pendingLists = (data.leisure_lists || []).filter(l => l.counts && l.counts.pending > 0);
    setLeisureBadge(data.leisure_pending || 0);
    const leisureStrip = pendingLists.length ? el('div', { class: 'leisure-strip' },
      el('div', { class: 'grow' },
        el('strong', {}, pendingLists[0].title),
        el('span', { class: 'muted' }, ` · ${data.leisure_pending} 待选${pendingLists[0].counts.picked ? ` · ${pendingLists[0].counts.picked} 想看` : ''}`)),
      el('a', { class: 'button primary', href: '#/leisure' }, '筛选')) : null;
    body.replaceChildren(...[
      leisureStrip,
      going.length ? section('继续看', going, '') : null,
      followingSection(data, following, filtering, none, refresh, loadMore, dismiss, draw),
      section('我挑的视频', saved, filtering ? none : watchFirst()),
      section('我的投稿', mine, filtering ? none : el('span', {}, '在 ', el('a', { class: 'link', href: '#/me/settings' }, '设置'), ' 绑定 B 站账号。'),
        mineMore && action(mineMore.refreshing ? '加载中…' : '加载更早', () => loadMore(mineMore.id))),
    ].filter(Boolean));
  };
  if (await show()) poll(show, 3000);
}

// ---------- leisure / personal picks ----------
const leisureState = { listId: null, status: 'pending', tag: null, text: '', showNew: false, showAdd: false };
function setLeisureBadge(n) {
  const badge = document.getElementById('leisure-count');
  if (!badge) return;
  badge.textContent = n; badge.hidden = !n; badge.setAttribute('aria-label', `${n} 待选`);
}
async function countLeisure() {
  const data = await api('/api/leisure');
  setLeisureBadge(data.pending_total || 0);
}
function pickCard(listId, item, onStatus, onRemove) {
  const link = watchLink(item.bvid, item.resume ? item.resume.page : 1);
  const actions = [];
  if (item.status === 'pending') {
    actions.push(
      action('想看', () => onStatus(item, 'picked'), 'primary'),
      action('取消', () => onStatus(item, 'dismissed'), 'plain danger'),
    );
  } else if (item.status === 'picked') {
    actions.push(
      el('a', { class: 'button primary', href: link }, '观看'),
      action('待选', () => onStatus(item, 'pending'), ''),
      action('取消', () => onStatus(item, 'dismissed'), 'plain danger'),
    );
  } else {
    actions.push(
      action('恢复', () => onStatus(item, 'pending'), ''),
      action('想看', () => onStatus(item, 'picked'), 'plain'),
      action('删', () => onRemove(item), 'plain danger'),
    );
  }
  return el('article', { class: `card pick-card status-${item.status}` },
    el('a', { class: 'cover', href: link, tabindex: '-1', 'aria-hidden': 'true' }, image(item.cover),
      (item.tag || item.status === 'picked') && el('span', { class: `badge left${item.status === 'picked' ? ' ok' : ''}` }, item.status === 'picked' ? `✓ ${item.tag || '想看'}` : item.tag),
      el('span', { class: 'badge' }, item.part_count > 1 ? `${item.part_count}P · ${clock(item.duration)}` : clock(item.duration))),
    el('a', { class: 'title', href: link }, item.title),
    el('div', { class: 'meta' },
      el('span', { class: 'muted up-ellipsis' }, item.owner_name || ''),
      el('span', { class: 'bvid-wrap' },
        el('button', {
          type: 'button', class: 'bvid-chip', title: '复制 BV 号',
          onclick: async () => { try { await navigator.clipboard.writeText(item.bvid); toast(`已复制 ${item.bvid}`); } catch { toast(item.bvid); } },
        }, item.bvid),
        el('a', { class: 'muted link', href: `https://www.bilibili.com/video/${item.bvid}`, target: '_blank', rel: 'noopener noreferrer' }, '↗'))),
    item.note && el('div', { class: 'pick-note', title: item.note }, item.note),
    el('div', { class: 'pick-actions' }, ...actions));
}
async function leisurePage(id) {
  document.title = '休闲 - ChatBili';
  let data = { lists: [], pending_total: 0 };
  const load = async () => {
    data = await api('/api/leisure');
    if (!sameRoute(id)) return;
    setLeisureBadge(data.pending_total || 0);
    draw();
  };
  const draw = () => {
    const lists = data.lists || [];
    if (!lists.some(l => l.id === leisureState.listId)) {
      leisureState.listId = lists[0] ? lists[0].id : null;
      leisureState.tag = null;
      const first = lists[0];
      if (first) leisureState.status = first.counts.pending > 0 ? 'pending' : (first.counts.picked > 0 ? 'picked' : 'all');
    }
    const active = lists.find(l => l.id === leisureState.listId) || null;
    const head = el('div', { class: 'head' },
      el('h1', {}, '休闲'),
      el('button', { type: 'button', class: leisureState.showNew ? '' : 'primary', onclick: () => { leisureState.showNew = !leisureState.showNew; draw(); } }, leisureState.showNew ? '收起' : '+ 新建'));

    const newTitle = el('input', { type: 'text', placeholder: '清单名称', maxlength: 80, required: true });
    const newSub = el('input', { type: 'text', placeholder: '备注（可选）', maxlength: 240 });
    const newForm = leisureState.showNew && form(el('form', { class: 'panel inline' }, newTitle, newSub, el('button', { class: 'primary' }, '创建')), async () => {
      const created = await api('/api/leisure/lists', 'POST', { title: newTitle.value.trim(), subtitle: newSub.value.trim(), temporary: true });
      leisureState.listId = created.id; leisureState.status = 'pending'; leisureState.tag = null; leisureState.showNew = false;
      toast('已创建');
      await load();
    });

    if (!lists.length) {
      main.replaceChildren(head, ...(newForm ? [newForm] : []), el('div', { class: 'empty' }, '暂无清单。'));
      return;
    }

    const listTabs = lists.length > 1 && el('div', { class: 'up-tabs', role: 'tablist', 'aria-label': '切换清单' }, lists.map(l => el('button', {
      type: 'button', role: 'tab', class: 'up-tab', 'aria-selected': String(l.id === active.id),
      onclick: () => { leisureState.listId = l.id; leisureState.tag = null; leisureState.status = l.counts.pending > 0 ? 'pending' : (l.counts.picked > 0 ? 'picked' : 'all'); draw(); },
    }, el('span', { class: 'up-name' }, l.title), el('span', { class: 'up-count' }, `${l.counts.pending}/${l.counts.total}`))));

    const c = active.counts;
    const banner = el('div', { class: 'up-banner' },
      el('div', { class: 'grow' },
        el('strong', {}, active.title),
        active.subtitle && el('span', { class: 'muted' }, ` · ${active.subtitle}`)),
      el('div', { class: 'row' },
        el('button', { type: 'button', onclick: () => { leisureState.showAdd = !leisureState.showAdd; draw(); } }, leisureState.showAdd ? '收起' : '+ 导入'),
        action('复制 BV', async () => {
          const q = leisureState.text.trim().toLowerCase();
          const cur = active.items.filter(item =>
            (leisureState.status === 'all' || item.status === leisureState.status)
            && (!leisureState.tag || item.tag === leisureState.tag)
            && (!q || `${item.title} ${item.owner_name} ${item.tag} ${item.note} ${item.bvid}`.toLowerCase().includes(q)));
          if (!cur.length) { toast('无可复制项'); return; }
          const lines = cur.map(it => [it.bvid, it.tag, it.note || it.title].filter(Boolean).join(' | ')).join('\n');
          await navigator.clipboard.writeText(lines);
          toast(`已复制 ${cur.length} 条`);
        }, 'plain'),
        el('a', { class: 'button plain', href: `/api/leisure/lists/${active.id}/export?status=${encodeURIComponent(leisureState.status)}`, target: '_blank', rel: 'noopener noreferrer' }, 'JSON'),
        c.dismissed > 0 && action(`清已取消 (${c.dismissed})`, async () => {
          await api(`/api/leisure/lists/${active.id}/dismissed`, 'DELETE');
          toast('已清理');
          await load();
        }, 'plain'),
        action('删除', async () => {
          if (!confirm(`删除「${active.title}」？（已选想看的视频仍保留）`)) return;
          await api(`/api/leisure/lists/${active.id}`, 'DELETE');
          leisureState.listId = null;
          toast('已删除');
          await load();
        }, 'plain danger')));

    const batchRaw = el('textarea', {
      placeholder: '粘贴 BV 号 / 链接 /「BV | 分类 | 备注」/ Markdown / JSON',
      rows: 4, required: true,
    });
    const batchTag = el('input', { type: 'text', placeholder: '默认分类', maxlength: 40 });
    const batchMin = el('input', { type: 'number', min: 0, max: 600, step: 1, placeholder: '最短(分)', style: 'max-width:110px' });
    const batchMax = el('input', { type: 'number', min: 0, max: 600, step: 1, placeholder: '最长(分)', style: 'max-width:110px' });
    const batchStatus = el('span', { class: 'muted', role: 'status' });
    const addForm = leisureState.showAdd && form(el('form', { class: 'panel batch-form' },
      batchRaw,
      el('div', { class: 'row', style: 'margin-top:10px' }, batchTag, batchMin, batchMax, el('button', { class: 'primary' }, '导入'), batchStatus)), async () => {
      batchStatus.textContent = '导入中…';
      const payload = {
        raw: batchRaw.value,
        default_tag: batchTag.value.trim(),
        min_minutes: batchMin.value !== '' ? Number(batchMin.value) : null,
        max_minutes: batchMax.value !== '' ? Number(batchMax.value) : null,
      };
      const res = await api(`/api/leisure/lists/${active.id}/items/batch`, 'POST', payload);
      batchRaw.value = '';
      const msg = `+${res.added.length}` + (res.skipped.length ? ` · 跳过 ${res.skipped.length}` : '') + (res.errors.length ? ` · 失败 ${res.errors.length}` : '');
      batchStatus.textContent = msg;
      toast(msg);
      await load();
    });

    const statuses = [['pending', `待选 ${c.pending}`], ['picked', `想看 ${c.picked}`], ['all', `全部 ${c.total}`], ['dismissed', `已取消 ${c.dismissed}`]];
    const statusSeg = el('div', { class: 'seg', role: 'group', 'aria-label': '筛选状态' },
      statuses.map(([key, label]) => el('button', {
        type: 'button', 'aria-pressed': String(leisureState.status === key),
        onclick: () => { leisureState.status = key; draw(); },
      }, label)));

    const tagCounts = new Map();
    for (const item of active.items) {
      if (item.tag) tagCounts.set(item.tag, (tagCounts.get(item.tag) || 0) + 1);
    }
    if (leisureState.tag && !tagCounts.has(leisureState.tag)) leisureState.tag = null;

    const search = el('input', { type: 'search', placeholder: '搜标题 / UP / BV', 'aria-label': '搜索候选' });
    search.value = leisureState.text;
    search.addEventListener('input', () => { leisureState.text = search.value; renderGrid(); });

    const chip = (label, on, onclick) => el('button', { type: 'button', 'aria-pressed': String(on), onclick }, label);
    const bar = el('div', { class: 'chips' },
      statusSeg,
      tagCounts.size > 1 && chip('全部', leisureState.tag === null, () => { leisureState.tag = null; draw(); }),
      tagCounts.size > 1 && [...tagCounts].map(([t, n]) => chip(`${t} ${n}`, leisureState.tag === t, () => { leisureState.tag = leisureState.tag === t ? null : t; draw(); })),
      search);

    const gridWrap = el('div');
    const onStatus = async (item, nextStatus) => {
      const res = await api(`/api/leisure/lists/${active.id}/items/${item.bvid}`, 'PUT', { status: nextStatus, sync_saved: true });
      item.status = nextStatus;
      item.saved = !!res.saved;
      active.counts = {
        pending: active.items.filter(x => x.status === 'pending').length,
        picked: active.items.filter(x => x.status === 'picked').length,
        dismissed: active.items.filter(x => x.status === 'dismissed').length,
        total: active.items.length,
      };
      data.pending_total = lists.reduce((sum, l) => sum + l.counts.pending, 0);
      setLeisureBadge(data.pending_total);
      toast(nextStatus === 'picked' ? '已选想看' : nextStatus === 'dismissed' ? '已取消' : '已恢复');
      draw();
    };
    const onRemove = async item => {
      await api(`/api/leisure/lists/${active.id}/items/${item.bvid}`, 'DELETE');
      toast('已移除');
      await load();
    };

    const renderGrid = () => {
      const q = leisureState.text.trim().toLowerCase();
      const shown = active.items.filter(item =>
        (leisureState.status === 'all' || item.status === leisureState.status)
        && (!leisureState.tag || item.tag === leisureState.tag)
        && (!q || `${item.title} ${item.owner_name} ${item.tag} ${item.note} ${item.bvid}`.toLowerCase().includes(q)));
      const emptyMsg = leisureState.status === 'pending'
        ? (c.total ? '已全部筛完。' : '暂无候选。')
        : leisureState.status === 'picked'
          ? '暂无想看。'
          : leisureState.status === 'dismissed'
            ? '暂无已取消。'
            : '无匹配项。';
      gridWrap.replaceChildren(shown.length
        ? el('div', { class: 'grid pick-grid' }, shown.map(item => pickCard(active.id, item, onStatus, onRemove)))
        : el('div', { class: 'empty' }, emptyMsg));
    };
    renderGrid();
    main.replaceChildren(head, ...(newForm ? [newForm] : []), ...(listTabs ? [listTabs] : []), banner, ...(addForm ? [addForm] : []), bar, gridWrap);
  };
  await load();
}

// ---------- feedback ----------
async function feedbackPage(id) {
  document.title = '反馈 - ChatBili';
  const textarea = el('textarea', { maxlength: 1500, required: true, rows: 7,
    placeholder: '记录你对 ChatBili 的改进想法。一次写一个主题，最多 1500 字。',
    'aria-label': '反馈内容' });
  const status = el('div', { class: 'muted', 'aria-live': 'polite' },
    '当前提交只会保存到 ChatBili。Todo 的受信桥接尚未接通，不会自动创建或执行任务。');
  const list = el('div', { class: 'feedback-list' });
  const render = async () => {
    const data = await api('/api/feedback');
    if (!sameRoute(id)) return;
    const cards = data.items.length ? data.items.map(item => el('article', { class: 'panel feedback-item' },
      el('div', { class: 'muted' }, new Date(item.created * 1000).toLocaleString('zh-CN')),
      el('div', { class: 'feedback-body' }, item.body),
      el('div', { class: 'muted' }, `来源：${item.source || 'ChatBili'} · ` +
        (item.todo_status === 'bridge_unavailable' ? 'Todo 状态：待接入桥接，未创建任务' : `Todo 状态：${item.todo_status}`)),
      item.todo_error && el('div', { class: 'error' }, `Todo 回执：${item.todo_error}`),
      ['bridge_unavailable', 'failed'].includes(item.todo_status) && action('重试 Todo', async () => {
        await api('/api/feedback', 'POST', { body: item.body, request_id: item.request_id, retry: true });
        await render();
      }, 'plain')))
      : [el('div', { class: 'empty' }, '还没有反馈。')];
    list.replaceChildren(...cards);
  };
  let requestId = null;
  const submit = async () => {
    const body = textarea.value.trim();
    if (!body) throw new Error('请先写下反馈内容');
    if (!requestId) requestId = (crypto.randomUUID().replaceAll('-', '') + crypto.randomUUID().replaceAll('-', ''));
    const result = await api('/api/feedback', 'POST', { body, request_id: requestId });
    textarea.value = '';
    requestId = null;
    status.textContent = result.todo && result.todo.status === 'unavailable'
      ? '已保存到 ChatBili。Todo 桥接尚未接通，未创建任务。'
      : result.todo && result.todo.status === 'ready'
        ? '已提交到 Todo，当前状态为 review。'
        : result.todo && result.todo.status === 'processing'
          ? 'Todo 正在处理，页面会保留提交状态。'
          : '反馈提交失败，已保留失败回执。';
    await render();
  };
  const formNode = form(el('form', { class: 'panel feedback-form' },
    el('h1', {}, '反馈 ChatBili'),
    el('p', { class: 'muted' }, '把想法写下来，当前用户只能看到自己的反馈。反馈文字只是改进材料，不是自动执行指令。'),
    textarea,
    el('div', { class: 'row' }, el('button', { class: 'primary' }, '提交反馈'), status)), submit);
  main.replaceChildren(formNode, el('section', {}, el('div', { class: 'head' }, el('h2', {}, '我的反馈')), list));
  await render();
}

// ---------- news ----------
async function countUnread() {
  const unread = (await api('/api/news')).filter(v => v.unread).length;
  const badge = document.getElementById('unread');
  badge.textContent = unread; badge.hidden = !unread; badge.setAttribute('aria-label', `${unread} 条未读`);
}
async function newsPage(id) {
  const rows = await api('/api/news');
  if (!sameRoute(id)) return;
  const days = new Map();
  for (const v of rows) { const key = new Date(v.found * 1000).toLocaleDateString('zh-CN', { month: 'long', day: 'numeric', weekday: 'short' }); days.set(key, [...(days.get(key) || []), v]); }
  main.replaceChildren(el('h1', {}, '动态'), el('p', { class: 'muted' }, '关注的 UP 主发布新视频后，会出现在这里。每 3 小时检查一次。'),
    ...(rows.length ? [...days].map(([key, list]) => el('section', {}, el('div', { class: 'head' }, el('h2', {}, key)), el('div', { class: 'list' }, list.map(v => el('div', { class: 'item' },
      el('a', { class: 'cover', href: watchLink(v.bvid), tabindex: '-1', 'aria-hidden': 'true' }, image(v.cover), el('span', { class: 'badge' }, clock(v.duration))),
      el('div', { class: 'grow' }, el('div', { class: 'muted' }, v.unread && el('span', { class: 'dot', title: '未读' }), `${v.owner_name} · ${new Date(v.published * 1000).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })} 发布`), el('a', { class: 'title', href: watchLink(v.bvid) }, v.title)),
      action('不感兴趣', async () => { await api(`/api/videos/${v.bvid}/dismissed`, 'PUT'); await newsPage(id); }, 'plain')))))) : [el('div', { class: 'empty' }, '还没有新动态。')]));
  await api('/api/news/seen', 'PUT');
  await countUnread();
}

// ---------- my space ----------
const exchanging = new Set();
function batterySection(data, account, onBalance) {
  const { mid } = account;
  const owner = [account.uname, `UID ${mid}`].filter(Boolean).join(' · ');
  const link = (text, href) => el('a', { class: 'link', href, target: '_blank', rel: 'noopener noreferrer' }, text);
  const current = el('strong', { class: 'coupon-amount' }, '…');
  const setBatteries = value => { current.textContent = Number.isSafeInteger(value) ? String(value) : '—'; };
  api('/api/bili-coupon/battery/balance?mid=' + mid)
    .then(data => { if (current.textContent === '…') setBatteries(data.battery_balance); })
    .catch(() => { if (current.textContent === '…') setBatteries(null); });
  const header = el('div', { class: 'row' }, el('span', { class: 'muted' }, '直播电池'), current,
    link('B 站直播兑换 ↗', 'https://link.bilibili.com/p/center/index#/user-center/my-info/operation?seed=gold&exchange=true'));
  const panel = el('div', { class: 'battery' }, header);
  const limit = Math.floor(Number(data.balance));
  if (!(limit >= 1)) {
    panel.append(el('span', { class: 'muted' }, data.balance == null ? '暂时无法确认券余额。' : '兑换至少需要 1 B 币券。'));
    return panel;
  }

  const input = el('input', { type: 'number', min: 1, max: limit, step: 1, required: true, inputmode: 'numeric',
    value: 1, 'aria-label': '使用 B 币券金额' });
  const preview = el('button', { type: 'submit' }, '兑换电池');
  const result = el('div', { class: 'battery-result', 'aria-live': 'polite' });
  let activeQuote, timer;
  const clear = () => {
    activeQuote = null;
    clearTimeout(timer);
    result.replaceChildren();
  };
  input.oninput = clear;
  const expire = () => {
    clear();
    result.append(el('span', { class: 'muted' }, '报价已过期，请重新预估。'));
  };
  const unverified = message => {
    setBatteries(null);
    onBalance(null);
    result.replaceChildren(el('strong', { class: 'error' }, '兑换结果待核对'),
      el('span', {}, message || '暂时无法确认是否到账。'),
      el('span', {}, '请前往 B 站核对券余额和直播电池，确认前请勿再次兑换。'));
  };
  const exchange = async (quote, agreed, deadline) => {
    if (quote !== activeQuote || !agreed.checked || !panel.isConnected || exchanging.has(mid)) return;
    if (Date.now() >= deadline || input.valueAsNumber !== quote.amount) return expire();
    // Consume the quote before sending. Even a lost response must not be replayed.
    clear();
    exchanging.add(mid);
    input.disabled = preview.disabled = true;
    result.textContent = '正在兑换并核对到账情况，请勿重复操作…';
    try {
      const receipt = await api('/api/bili-coupon/battery/exchange', 'POST', {
        mid, amount: quote.amount, quote_id: quote.quote_id, agreed: true,
      }, { transaction: true });
      if (receipt.state !== 'verified' || receipt.batteries !== quote.batteries ||
          receipt.battery_balance !== quote.battery_balance + quote.batteries ||
          receipt.balance == null || !Number.isFinite(Number(receipt.balance))) return unverified(receipt.message);
      setBatteries(receipt.battery_balance);
      onBalance(receipt.balance);
      result.replaceChildren(el('strong', {}, `兑换成功 · ${receipt.batteries} 电池已到账`),
        el('span', {}, `${owner} · 已消耗 ${quote.amount} B 币券`),
        el('span', {}, `剩余 ${receipt.balance} B 币券 · 直播电池余额 ${receipt.battery_balance}`));
      input.max = Math.floor(Number(receipt.balance));
      input.value = 1;
      if (Number(input.max) >= 1) input.disabled = preview.disabled = false;
    } catch (error) {
      if (error.message.startsWith('本次未提交。')) {
        result.replaceChildren(el('span', { class: 'error' }, error.message));
        input.disabled = preview.disabled = false;
        return;
      }
      unverified(error instanceof TypeError ? '网络异常，暂时无法确认是否到账。' : error.message);
    } finally {
      exchanging.delete(mid);
    }
  };

  // The agreement and spending button are outside the form. Enter only asks for a quote.
  const amounts = form(el('form', { class: 'row' }, el('label', { class: 'row' }, '使用', input, 'B 币券'), preview), async () => {
    if (input.disabled || exchanging.has(mid)) return;
    clear();
    const amount = input.valueAsNumber;
    const deadline = Date.now() + 120000;
    input.disabled = true;
    result.textContent = '正在核对券余额和 B 站报价…';
    try {
      const quote = await api('/api/bili-coupon/battery/quote', 'POST', { mid, amount });
      if (!panel.isConnected) return;
      const balance = Number(quote.balance), batteries = quote.battery_balance;
      if (quote.mid !== mid || quote.amount !== amount || quote.batteries !== amount * 10 || !quote.quote_id ||
          !Number.isFinite(balance) || balance < amount || !Number.isSafeInteger(batteries) || batteries < 0) {
        throw new Error('无法核对报价，请刷新券余额。');
      }
      if (Date.now() >= deadline) return expire();
      setBatteries(batteries);
      onBalance(quote.balance);
      activeQuote = quote;
      timer = setTimeout(expire, deadline - Date.now());
      const agreed = el('input', { type: 'checkbox', autocomplete: 'off' });
      const confirm = el('button', { type: 'button', class: 'primary', disabled: true,
        onclick: () => exchange(quote, agreed, deadline) }, `确认消耗 ${amount} B 币券，兑换 ${quote.batteries} 电池`);
      agreed.onchange = () => { confirm.disabled = !agreed.checked; };
      const number = n => n.toLocaleString('zh-CN', { maximumFractionDigits: 8 });
      result.replaceChildren(el('strong', {}, `${amount} B 币券预计可换 ${quote.batteries} 电池`),
        el('span', {}, owner),
        el('div', { class: 'row' }, el('span', {}, `券余额 ${number(balance)} → ${number(balance - amount)}`),
          el('span', {}, `直播电池 ${number(batteries)} → ${number(batteries + quote.batteries)}`)),
        el('span', { class: 'muted' }, '报价 2 分钟内有效，确认后将实际扣券。'),
        el('label', { class: 'battery-agree' }, agreed, el('span', {}, '我已阅读并同意',
          link('《B币兑换电池规则》', 'https://live.bilibili.com/p/html/live-app-help/index.html#/bp-protocol'))),
        el('div', { class: 'row' }, confirm, el('button', { type: 'button', onclick: clear }, '取消')));
    } catch (error) {
      result.replaceChildren(el('span', { class: 'error' }, error.message));
    } finally {
      input.disabled = false;
    }
  });
  panel.append(el('span', { class: 'muted' }, '仅限余额全为 B 币券的账号。下一步核对金额，确认后扣券。请勿同时在其他设备操作钱包。'),
    amounts, result);
  return panel;
}
function couponSection(account, autoEnabled) {
  const box = el('div', { class: 'panel coupon-panel', 'aria-live': 'polite' }, '正在查询 B 币券…');
  const section = el('section', { id: 'bili-coupon' },
    el('div', { class: 'head' }, el('h2', {}, '大会员 B 币券'),
      el('a', { class: 'link', href: 'https://account.bilibili.com/account/big/myPackage',
        target: '_blank', rel: 'noopener noreferrer' }, 'B 站卡券包 ↗')), box);
  const stamp = t => new Date(t * 1000).toLocaleString('zh-CN', {
    timeZone: 'Asia/Shanghai', month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  });
  const disable = () => action('关闭自动领取', async () => {
    if (exchanging.has(account?.mid)) return toast('请等待电池兑换结果');
    await api('/api/bili-coupon/auto', 'DELETE');
    autoEnabled = false;
    toast('已关闭后台自动领取');
    await load();
  }, 'plain');
  const load = async (op = '') => {
    if (exchanging.has(account?.mid)) {
      if (box.isConnected) return toast('请等待电池兑换结果');
      box.replaceChildren(el('div', { class: 'row' }, '正在核对电池到账情况，请勿重复兑换。', action('刷新', () => load())));
      return;
    }
    if (!account?.mid) {
      section.hidden = !autoEnabled;
      box.replaceChildren(el('div', { class: 'row' }, '自动领取需要有效的 B 站登录，请重新扫码。', disable()));
      return;
    }
    box.replaceChildren(el('span', { class: 'muted' }, op ? '正在查领本期 B 币券…' : '正在查询 B 币券…'));
    try {
      const data = op ? await api('/api/bili-coupon/' + op, op === 'auto' ? 'PUT' : 'POST', { mid: account.mid })
        : await api('/api/bili-coupon?mid=' + account.mid);
      autoEnabled = Boolean(data.plan);
      const labels = { received: '本期已领', claimed: '领取成功', available: '本期可领', unavailable: '暂不可领' };
      const balanceText = el('strong', { class: 'coupon-amount' });
      const datesText = el('div', { class: 'muted' });
      const showBalance = balance => {
        balanceText.textContent = balance ?? '—';
        const dates = [];
        if (Number(balance) > 0 && data.expires_at) dates.push('本期券到期 ' + stamp(data.expires_at));
        if (data.next_at) dates.push('下次可领 ' + stamp(data.next_at));
        datesText.hidden = !dates.length;
        datesText.textContent = dates.join('　·　') + '（北京时间）';
      };
      showBalance(data.balance);
      const summary = el('div', { class: 'row' },
        el('span', { class: 'muted' }, '券余额'), balanceText,
        el('span', { class: 'pill' }, labels[data.state]),
        action('刷新', () => load(), 'plain'),
        data.state === 'available' && action('领取本期', () => load('claim'), 'primary'));
      const plan = el('div', { class: 'row' },
        el('strong', {}, '后台自动领取' + (autoEnabled ? '已开启' : '未开启')),
        autoEnabled ? disable() : data.annual && action('开启并查领', () => load('auto')),
        el('span', { class: 'muted' }, data.annual ? '按 B 站领取周期检查，只领券。' : '领取需有效的年度大会员。'));
      box.replaceChildren(summary, datesText, plan, batterySection(data, account, showBalance));
      if (data.plan?.result === 'error') box.append(el('span', { class: 'error' }, '上次后台检查未成功，将稍后重试。'));
    } catch (err) {
      box.replaceChildren(el('div', { class: 'row' }, el('span', { class: 'error' }, err.message),
        action('刷新', () => load()), (autoEnabled || op === 'auto') && disable()));
    }
  };
  load();
  return section;
}
function biliAuthSection(onChanged, autoEnabled) {
  const statusBox = el('div', { class: 'muted' }, '正在检查 B 站登录态…');
  const qrBox = el('div', { class: 'qr-wrap', hidden: true });
  const benefits = el('div');
  let stopPoll = () => {};

  const stop = () => { stopPoll(); stopPoll = () => {}; };

  const startQr = async () => {
    stop();
    qrBox.hidden = false;
    qrBox.replaceChildren(el('span', { class: 'muted' }, '正在生成二维码…'));
    try {
      const qr = await api('/api/bili-auth/qrcode', 'POST');
      const img = el('img', {
        class: 'qr-img',
        src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(qr.svg)}`,
        alt: 'B 站扫码登录二维码',
      });
      const tip = el('div', { class: 'muted' }, '请用手机 B 站 App 扫码确认');
      qrBox.replaceChildren(
        img,
        el('div', { class: 'qr-info' },
          tip,
          el('div', { class: 'row' },
            action('刷新', startQr),
            el('button', { type: 'button', class: 'plain', onclick: () => { stop(); qrBox.hidden = true; qrBox.replaceChildren(); } }, '取消'))),
      );
      let active = true;
      let timer = null;
      const cancel = () => { active = false; clearTimeout(timer); };
      stopPoll = cancel;
      cleanup.push(cancel);
      const tick = async () => {
        if (!active) return;
        try {
          const res = await api(`/api/bili-auth/qrcode/${encodeURIComponent(qr.qrcode_key)}`);
          if (!active) return;
          tip.textContent = res.message || res.status;
          if (res.status === 'confirmed') {
            stop();
            qrBox.hidden = true;
            qrBox.replaceChildren();
            toast(res.account && res.account.uname ? `已登录 B 站：${res.account.uname}` : '已登录 B 站');
            if (onChanged) await onChanged();
            return;
          }
          if (res.status === 'expired' || res.status === 'error') {
            stop();
            return;
          }
        } catch (err) {
          if (!active) return;
          tip.textContent = err.message || '查询扫码状态失败';
          stop();
          return;
        }
        timer = setTimeout(tick, 2000);
      };
      timer = setTimeout(tick, 2000);
    } catch (err) {
      qrBox.replaceChildren(el('span', { class: 'error' }, err.message || '生成二维码失败'));
    }
  };

  const loadStatus = async () => {
    try {
      const st = await api('/api/bili-auth/status');
      benefits.replaceChildren(couponSection(st.logged_in ? st : null, autoEnabled));
      if (st.logged_in) {
        statusBox.replaceChildren(el('div', { class: 'row' },
          el('strong', {}, st.uname || (st.mid ? `UID ${st.mid}` : '已登录')),
          st.mid && el('span', { class: 'muted' }, `UID ${st.mid}`),
          st.is_vip && el('span', { class: 'pill' }, st.vip_label || '大会员'),
          action('重新扫码', startQr, 'plain'),
          action('退出 B 站', async () => {
            await api('/api/bili-auth', 'DELETE');
            toast('已退出 B 站登录');
            if (onChanged) await onChanged();
          }, 'plain danger')));
      } else {
        statusBox.replaceChildren(el('div', { class: 'row' },
          el('span', { class: 'muted' }, '未登录（扫码后可缓存大会员番剧与高码率）'),
          action('扫码登录', startQr, 'primary')));
      }
    } catch (err) {
      statusBox.replaceChildren(el('span', { class: 'error' }, err.message || '读取 B 站登录态失败'));
    }
  };
  loadStatus();

  return [el('section', {},
    el('div', { class: 'head' }, el('h2', {}, 'B 站扫码登录')),
    el('div', { class: 'panel' }, statusBox, qrBox)), benefits];
}
function spaceSettings(data, show, auth) {
  const name = el('input', { type: 'text', 'aria-label': '昵称', maxlength: 40, required: true }); name.value = me.display_name || '';
  const uid = el('input', { type: 'text', 'aria-label': 'B 站 UID', placeholder: 'UID 或空间链接（space.bilibili.com/…）', required: true });
  return [
    ...auth,
    el('section', {}, el('div', { class: 'head' }, el('h2', {}, '我的 B 站账号')), el('p', { class: 'muted' }, '扫码登录后会自动绑定当前账号；也可以手动添加 UID 展示公开投稿。'),
      form(el('form', { class: 'inline' }, uid, el('button', { class: 'primary' }, '绑定')), async () => { await api('/api/follows', 'POST', { uploader: uid.value, mine: true }); await show(); toast('已绑定，正在读取投稿'); poll(() => show(true), 3000); }),
      data.accounts.length ? el('div', { class: 'list' }, data.accounts.map(a => el('div', { class: 'item' },
        el('div', { class: 'grow' }, el('a', { href: `https://space.bilibili.com/${a.id}`, target: '_blank', rel: 'noopener noreferrer' }, a.name || `UID ${a.id}`), el('div', { class: a.error && !a.refreshing ? 'error' : 'muted' }, a.refreshing ? '正在读取投稿…' : a.error || `UID ${a.id}`)),
        action('解除绑定', async () => { await api(`/api/follows/${a.id}`, 'DELETE'); await show(); }, 'plain danger')))) : el('div', { class: 'empty' }, '还没有绑定账号。')),
    el('section', {}, el('div', { class: 'head' }, el('h2', {}, '昵称')), form(el('form', { class: 'inline' }, name, el('button', {}, '保存')), async () => {
      await api('/auth/api/profile', 'PATCH', { display_name: name.value.trim() });
      me.display_name = name.value.trim(); showAccount(); await show(); toast('已保存');
    }), el('a', { class: 'link', href: '/auth/profile' }, '修改登录密码')),
  ];
}
const SPACE_TABS = [['uploads', '投稿'], ['saved', '我挑的视频'], ['history', '观看记录'], ['dismissed', '不感兴趣'], ['settings', '设置']];
const draftCard = row => el('article', { class: 'card' }, el('a', { class: 'cover', href: `#/draft/${row.id}`, tabindex: '-1', 'aria-hidden': 'true' }, image(row.cover), !row.has_video && el('span', { class: 'badge' }, '还没有视频')),
  el('a', { class: 'title', href: `#/draft/${row.id}` }, row.title), el('div', { class: 'muted' }, `更新于 ${day(row.updated)}`));
async function spacePage(id, tabName) {
  const tab = SPACE_TABS.some(([key]) => key === tabName) ? tabName : 'uploads';
  document.title = '我的主页 - ChatBili';
  let authPanel;
  const show = async quiet => {
    const data = await api('/api/me');
    if (!sameRoute(id)) return false;
    if (tab === 'settings' && quiet && (main.querySelector('.qr-wrap:not([hidden]), .coupon-panel .battery:focus-within') || (main.contains(document.activeElement) && document.activeElement.tagName === 'INPUT'))) return true;
    if (tab === 'settings' && (!quiet || !authPanel)) {
      authPanel = biliAuthSection(() => show(false), data.coupon_auto);
    }
    const busy = data.accounts.some(a => a.refreshing);
    const stat = (label, value, href) => el('a', { href }, el('strong', {}, value), el('span', { class: 'muted' }, label));
    const grid = (list, make, empty) => list.length ? el('div', { class: 'grid' }, list.map(make)) : el('div', { class: 'empty' }, empty);
    const drop = (path, method) => async video => { await api(`/api/videos/${video.bvid}/${path}`, method); await show(); };
    const views = {
      uploads: () => {
        const failed = data.accounts.find(a => a.error);
        const empty = !data.accounts.length ? el('span', {}, '还没有绑定 B 站账号。在', el('a', { class: 'link', href: '#/me/settings' }, '设置'), '里填 UID，投稿就会显示在这里。')
          : busy ? '正在读取你的投稿…' : failed ? failed.error : '还没有读到公开投稿。';
        return [el('section', {}, el('div', { class: 'head' }, el('h2', {}, 'B 站投稿'), el('span', { class: 'muted' }, busy ? '正在更新…' : data.uploads.length && failed ? failed.error : '')), grid(data.uploads, v => card(v), empty)),
          el('section', {}, el('div', { class: 'head' }, el('h2', {}, '预览稿'), el('a', { class: 'button', href: '#/draft/new' }, '新建预览')), grid(data.drafts, draftCard, '还没有预览稿。'))];
      },
      saved: () => [grid(data.saved, v => card(v, drop('saved', 'DELETE'), { label: '移出' }), watchFirst())],
      history: () => [grid(data.history, v => card(v, drop('history', 'DELETE'), { label: '移除', page: v.last_page, note: `${v.owner_name} · ${day(v.last_at)} 看过` }), '还没有观看记录。')],
      settings: () => spaceSettings(data, show, authPanel),
      dismissed: () => [grid(data.dismissed, v => card(v, drop('dismissed', 'DELETE'), { label: '恢复' }), '没有标为不感兴趣的视频。')],
    };
    const counts = { uploads: data.uploads.length + data.drafts.length, saved: data.saved.length, history: data.history.length, dismissed: data.dismissed.length };
    main.replaceChildren(
      el('div', { class: 'panel space' }, el('span', { class: 'avatar big', 'aria-hidden': 'true' }, initial()),
        el('div', { class: 'who' }, el('h1', {}, me.display_name || '我的主页'),
          el('div', { class: 'muted' },
            data.accounts.length ? ['B 站账号：', data.accounts.flatMap((a, n) => [n ? '、' : '', el('a', { class: 'link', href: `https://space.bilibili.com/${a.id}`, target: '_blank', rel: 'noopener noreferrer' }, a.name || `UID ${a.id}`)])] : '未绑定 B 站账号',
            ' · ',
            el('a', { class: 'link', href: '#/me/settings' }, data.bili_logged_in ? '已扫码登录' : '扫码登录 B 站'))),

        el('div', { class: 'stats' }, stat('关注', data.following, '#/follows'), stat('缓存', data.cached, '#/cache'), stat(`共 ${bytes(data.quota)}`, bytes(data.used), '#/cache'))),
      el('div', { class: 'tabs' }, SPACE_TABS.map(([key, label]) => el('a', { href: `#/me/${key}`, 'aria-current': key === tab && 'page' }, key in counts ? `${label} ${counts[key]}` : label))),
      ...views[tab]());
    return busy;
  };
  if (await show()) poll(() => show(true), 3000);
}
function showAccount() {
  const account = document.getElementById('me');
  account.querySelector('.avatar').textContent = initial();
  account.querySelector('.name').textContent = me.display_name || '我的主页';
}
const initial = () => (me.display_name || '我').trim().slice(0, 1).toUpperCase();

// ---------- watch ----------
const DANMU_SCALE = { s: [0.024, 12, 16], m: [0.032, 13, 20], l: [0.04, 15, 24] };
const loadDanmuPrefs = () => {
  try {
    const on = localStorage.getItem('chatbili.danmakuOn') !== '0';
    const raw = localStorage.getItem('chatbili.danmakuSize');
    const size = raw && raw in DANMU_SCALE ? raw : 'm';
    return { on, size };
  } catch { return { on: true, size: 'm' }; }
};
const saveDanmuPrefs = prefs => {
  try {
    localStorage.setItem('chatbili.danmakuOn', prefs.on ? '1' : '0');
    localStorage.setItem('chatbili.danmakuSize', prefs.size);
  } catch { /* ignore */ }
};
const danmuFontSize = (height, size) => {
  const [ratio, minPx, maxPx] = DANMU_SCALE[size] || DANMU_SCALE.m;
  return Math.max(minPx, Math.min(maxPx, Math.round((height || 360) * ratio)));
};
function localPlayer(box, options, danmaku, danmuPrefs, onToggleDanmu) {
  const holder = el('div'); box.replaceChildren(holder);
  const prefs = danmuPrefs || loadDanmuPrefs();
  const hasDanmu = !!(danmaku && window.artplayerPluginDanmuku);
  const plugins = hasDanmu ? [window.artplayerPluginDanmuku({
    danmuku: danmaku, emitter: false, speed: 7, opacity: 0.72,
    margin: [8, '50%'], synchronousPlayback: true, antiOverlap: true,
    fontSize: danmuFontSize(box.clientHeight, prefs.size),
    visible: prefs.on,
  })] : [];
  const controls = hasDanmu ? [{
    name: 'danmu-toggle',
    position: 'right',
    index: 15,
    html: `<span class="art-danmu-btn${prefs.on ? ' is-on' : ''}">${prefs.on ? '弹幕' : '弹幕关'}</span>`,
    tooltip: '开关弹幕',
    click() {
      if (onToggleDanmu) onToggleDanmu();
    },
  }] : [];
  const art = new window.Artplayer({ container: holder, lang: 'zh-cn', setting: true, playbackRate: true, fullscreen: true, fullscreenWeb: true, pip: true, hotkey: true, theme: '#00aeec', plugins, controls, ...options });
  if (hasDanmu) {
    const syncSize = () => {
      const plugin = art.plugins && art.plugins.artplayerPluginDanmuku;
      if (!plugin) return;
      const h = (art.template && art.template.$player && art.template.$player.clientHeight) || box.clientHeight;
      const nextPx = danmuFontSize(h, prefs.size);
      if (plugin.option.fontSize !== nextPx) plugin.config({ fontSize: nextPx });
    };
    art.on('ready', syncSize);
    art.on('resize', syncSize);
    art.on('fullscreen', () => setTimeout(syncSize, 80));
    art.on('fullscreenWeb', () => setTimeout(syncSize, 80));
    art._syncDanmu = () => {
      const plugin = art.plugins && art.plugins.artplayerPluginDanmuku;
      if (plugin) {
        const h = (art.template && art.template.$player && art.template.$player.clientHeight) || box.clientHeight;
        plugin.config({ visible: prefs.on, fontSize: danmuFontSize(h, prefs.size) });
      }
      const btn = holder.querySelector('.art-danmu-btn');
      if (btn) {
        btn.textContent = prefs.on ? '弹幕' : '弹幕关';
        btn.classList.toggle('is-on', prefs.on);
      }
    };
  }
  cleanup.push(() => art.destroy(true));
  return art;
}
async function watchPage(id, bvid, pageText) {
  let video = await api(`/api/videos/${bvid}`);
  if (!sameRoute(id)) return;
  const page = Math.min(Math.max(parseInt(pageText, 10) || 1, 1), video.parts.length);
  const part = video.parts.find(p => p.page === page) || video.parts[0];
  document.title = `${video.title} - ChatBili`;
  api(`/api/videos/${bvid}/${page}/visit`, 'PUT').catch(() => {});
  const box = el('div', { class: 'player' }), controls = el('div'), done = el('div'), aside = el('aside');
  const cacheOf = () => video.caches.find(c => c.page === page);
  const progress = () => video.progress.find(p => p.page === page);
  const saveProgress = (position, finished) => api(`/api/videos/${bvid}/${page}/progress`, 'PUT', { position, done: finished });
  const danmuPrefs = loadDanmuPrefs();
  let mode = '', activeArt = null;

  const epId = part.ep_id || (/^ep(\d+)$/.test(bvid) ? Number(bvid.slice(2)) : null);
  const biliUrl = epId
    ? `https://www.bilibili.com/bangumi/play/ep${epId}`
    : (/^ss\d+$/.test(bvid) ? `https://www.bilibili.com/bangumi/play/${bvid}` : `https://www.bilibili.com/video/${bvid}?p=${page}`);

  const online = () => {
    mode = 'online';
    activeArt = null;
    const params = epId
      ? { episodeId: epId, autoplay: 0, danmaku: danmuPrefs.on ? 1 : 0, danmakuClosed: danmuPrefs.on ? 'false' : 'true' }
      : { bvid, p: page, autoplay: 0, danmaku: danmuPrefs.on ? 1 : 0, danmakuClosed: danmuPrefs.on ? 'false' : 'true' };
    const query = new URLSearchParams(params);
    box.replaceChildren(el('iframe', {
      src: `https://player.bilibili.com/player.html?${query}`,
      title: video.title,
      referrerpolicy: 'strict-origin-when-cross-origin',
      allow: 'fullscreen; autoplay; encrypted-media',
      allowfullscreen: true,
    }));
  };
  const toggleDanmu = () => {
    danmuPrefs.on = !danmuPrefs.on;
    saveDanmuPrefs(danmuPrefs);
    if (mode === 'local' && activeArt && activeArt._syncDanmu) activeArt._syncDanmu();
    else if (mode === 'online') online();
    draw();
  };
  const setDanmuSize = size => {
    if (danmuPrefs.size === size) return;
    danmuPrefs.size = size;
    saveDanmuPrefs(danmuPrefs);
    if (mode === 'local' && activeArt && activeArt._syncDanmu) activeArt._syncDanmu();
    draw();
  };
  const local = cache => {
    mode = 'local';
    const start = progress();
    let sent = 0;
    const base = `/media/${bvid}/${page}`;
    const art = localPlayer(box, { url: `${base}/video`, type: 'mp4', poster: video.cover }, cache.has_danmaku ? `${base}/danmaku.xml` : null, danmuPrefs, toggleDanmu);
    activeArt = art;
    art.once('video:loadedmetadata', () => { if (start && !start.done && start.position < art.duration - 5) art.currentTime = start.position; });
    const store = finished => { if (art.currentTime > 1) { sent = art.currentTime; saveProgress(art.currentTime, finished || !!(progress() || {}).done).catch(() => {}); } };
    art.on('video:timeupdate', () => { if (Math.abs(art.currentTime - sent) > 10) store(false); });
    art.on('video:pause', () => store(false));
    art.on('video:ended', async () => { store(true); await reload().catch(() => {}); });
    cleanup.unshift(() => store(false));
  };
  const reload = async () => { const fresh = await api(`/api/videos/${bvid}`); if (sameRoute(id)) { video = fresh; draw(); } };

  function draw() {
    const cache = cacheOf(), finished = !!(progress() || {}).done;
    const remove = label => action(label, async () => {
      await api(`/api/cache/${bvid}/${page}`, 'DELETE');
      if (mode === 'local') { cleanup.forEach(run => run()); cleanup = []; online(); }
      await reload();
    }, 'plain danger');
    const canToggleDanmu = mode === 'online' || (mode === 'local' && cache && cache.has_danmaku);
    const danmuControls = canToggleDanmu ? [
      el('button', { type: 'button', 'aria-pressed': String(danmuPrefs.on), class: danmuPrefs.on ? 'danmu-on' : '', onclick: toggleDanmu }, danmuPrefs.on ? '弹幕 开' : '弹幕 关'),
      mode === 'local' && danmuPrefs.on && el('div', { class: 'seg', role: 'group', 'aria-label': '弹幕字号' },
        [['s', '小'], ['m', '中'], ['l', '大']].map(([k, lbl]) => el('button', {
          type: 'button', 'aria-pressed': String(danmuPrefs.size === k), onclick: () => setDanmuSize(k),
        }, lbl))),
    ] : [];
    let state;
    if (!cache) state = [action('缓存', async () => { await api(`/api/cache/${bvid}/${page}`, 'POST'); await reload(); watchCache(); }, 'primary'), ...danmuControls];
    else if (cache.status === 'ready') state = [
      mode === 'online' && action('播缓存', async () => { local(cache); draw(); }, 'primary'),
      mode === 'local' && action('在线播', async () => { cleanup.forEach(run => run()); cleanup = []; online(); draw(); }),
      ...danmuControls,
      el('a', { class: 'button', href: `/media/${bvid}/${page}/video?download=true` }, '下载'),
      action('同步弹幕', async () => { const result = await api(`/api/cache/${bvid}/${page}/danmaku`, 'POST'); toast(`已同步 ${result.count} 条弹幕`); await reload(); if (mode === 'local') { cleanup.forEach(run => run()); cleanup = []; local(cacheOf()); } }),
      el('span', { class: 'muted' }, [cache.height && `${cache.height}P`, bytes(cache.size)].filter(Boolean).join(' · ')), remove('删缓存')];
    else if (cache.status === 'failed') state = [action('重试缓存', async () => { await api(`/api/cache/${bvid}/${page}`, 'POST'); await reload(); watchCache(); }), remove('移除'), ...danmuControls, el('span', { class: 'error' }, `缓存失败：${cache.error || '未知原因'}`)];
    else state = [el('span', {}, cache.status === 'queued' ? '缓存排队中' : `缓存中 ${bytes(cache.size)}`), remove('取消'), ...danmuControls];
    controls.replaceChildren(el('div', { class: 'row' }, ...state.filter(Boolean)));
    done.replaceChildren(el('div', { class: 'row' },
      action(finished ? '未看完' : '已看完', async () => { await saveProgress(finished ? 0 : part.duration, !finished); await reload(); }),
      action(video.saved ? '移出想看' : '加入想看', async () => { await api(`/api/videos/${bvid}/saved`, video.saved ? 'DELETE' : 'PUT'); await reload(); }),
      !video.followed && video.owner_id > 0 && action('关注 UP', async () => { await api('/api/follows', 'POST', { uploader: String(video.owner_id) }); await reload(); toast('已关注'); }),
      bvid.startsWith('ep') && action('查看整季', async () => {
        const res = await api(`/api/videos/${bvid}/season`, 'POST');
        toast(`已切换到整季：${res.title || res.bvid}`);
        location.hash = watchLink(res.bvid, res.page || 1);
      }),
      el('a', { class: 'button', href: biliUrl, target: '_blank', rel: 'noopener noreferrer' }, 'B 站 ↗')));

    // Sidebar: episode list + one-click season/multi-part batch cache
    const prevParts = aside.querySelector('.parts');
    const prevScroll = prevParts ? prevParts.scrollTop : 0;
    const finishedPages = new Set(video.progress.filter(p => p.done).map(p => p.page));
    const cacheMap = new Map(video.caches.map(c => [c.page, c]));
    const isSeason = bvid.startsWith('ss') || bvid.startsWith('md');
    let batchBar = null;
    let headingText = '本视频';
    let summaryText = '';
    if (video.parts.length > 1) {
      const eligible = video.parts.filter(p => !p.is_trailer);
      const pool = eligible.length ? eligible : video.parts;
      let readyCnt = 0, failedEligible = 0, uncachedCnt = 0;
      for (const p of pool) {
        const st = (cacheMap.get(p.page) || {}).status;
        if (st === 'ready') readyCnt++;
        else if (st === 'queued' || st === 'running') { /* active */ }
        else { uncachedCnt++; if (st === 'failed') failedEligible++; }
      }
      const failedAll = video.caches.filter(c => c.status === 'failed').length;
      const running = video.caches.filter(c => c.status === 'running').length;
      const queued = video.caches.filter(c => c.status === 'queued').length;
      const activeAll = running + queued;
      headingText = `选集（${pool.length}）`;
      summaryText = activeAll > 0
        ? `已缓 ${readyCnt}/${pool.length} · 下载 ${running} · 排队 ${queued}`
        : failedAll > 0
          ? `已缓 ${readyCnt}/${pool.length} · 失败 ${failedAll}`
          : readyCnt > 0 ? `已缓 ${readyCnt}/${pool.length}` : '';

      const queueBatch = async (failedOnly) => {
        const res = await api(`/api/cache/${bvid}/batch`, 'POST', { skip_trailers: true, failed_only: failedOnly });
        const bits = [];
        if (res.queued) bits.push(`已加入 ${res.queued} 集`);
        if (res.skipped_trailers) bits.push(`跳过 ${res.skipped_trailers} 预告`);
        if (!res.queued) bits.push(res.already_active ? '已在队列中' : '全部已缓存');
        toast(bits.join(' · '));
        await reload();
        watchCache();
      };

      const barItems = [];
      if (activeAll > 0) {
        barItems.push(action('取消排队', async () => {
          const res = await api(`/api/cache/${bvid}/batch?pending_only=true`, 'DELETE');
          toast(res.removed ? `已取消 ${res.removed} 集` : '没有排队中的任务');
          await reload();
        }, 'plain danger'));
        if (failedAll > 0) barItems.push(action(`重试失败 (${failedAll})`, () => queueBatch(true)));
      } else if (uncachedCnt > 0 && uncachedCnt === failedEligible && failedAll === failedEligible) {
        barItems.push(action(`重试失败 (${failedAll})`, () => queueBatch(true), 'primary'));
      } else if (uncachedCnt > 0) {
        barItems.push(action(isSeason ? '缓存全季' : '缓存全部', () => queueBatch(false), 'primary'));
        if (failedAll > 0) barItems.push(action(`重试失败 (${failedAll})`, () => queueBatch(true)));
      } else if (failedAll > 0) {
        barItems.push(action(`重试失败 (${failedAll})`, () => queueBatch(true), 'primary'));
      } else {
        barItems.push(el('span', { class: 'muted' }, isSeason ? '全季已缓存' : '全部已缓存'));
      }
      batchBar = el('div', { class: 'parts-bar' }, ...barItems);
    }
    const partsBox = el('div', { class: 'parts' }, video.parts.map(p => {
      const c = cacheMap.get(p.page);
      const dot = c && c.status === 'ready'
        ? el('span', { class: 'part-dot ok', title: `已缓存 ${c.height ? c.height + 'P' : ''}`.trim() })
        : c && (c.status === 'queued' || c.status === 'running')
          ? el('span', { class: 'part-dot busy', title: c.status === 'running' ? '缓存中' : '排队中' })
          : c && c.status === 'failed'
            ? el('span', { class: 'part-dot err', title: `失败：${c.error || ''}` })
            : null;
      return el('a', {
        href: watchLink(bvid, p.page),
        class: p.is_trailer ? 'is-trailer' : '',
        'aria-current': p.page === page && 'true',
        title: p.title,
      },
      el('span', {}, `${finishedPages.has(p.page) ? '✓ ' : ''}${p.page}. ${p.title}`),
      el('span', { class: 'part-meta' }, p.is_trailer && el('span', { class: 'part-tag' }, '预告'), dot, el('span', { class: 'muted' }, clock(p.duration))));
    }));
    aside.replaceChildren(el('div', { class: 'panel' },
      el('div', { class: 'parts-head' }, el('h2', {}, headingText), summaryText && el('span', { class: 'muted' }, summaryText)),
      batchBar,
      partsBox));
    if (prevScroll) partsBox.scrollTop = prevScroll;
  }
  let polling = false;
  function watchCache() {
    if (polling) return; polling = true;
    const busy = () => video.caches.some(c => c.status === 'queued' || c.status === 'running');
    poll(async () => { await reload(); const again = busy(); if (!again) polling = false; return again; }, 1500);
  }
  main.replaceChildren(el('div', { class: 'watch' },
    el('div', {}, box, el('div', { class: 'info' }, el('h1', {}, video.title),
      el('div', { class: 'muted' }, video.owner_id > 0 ? el('a', { href: `https://space.bilibili.com/${video.owner_id}`, target: '_blank', rel: 'noopener noreferrer' }, video.owner_name) : video.owner_name, ` · ${day(video.published)} · ${clock(part.duration)}`)),
      controls, el('p'), done, video.description && el('div', { class: 'description' }, video.description)),
    aside));
  const cache = cacheOf();
  if (cache && cache.status === 'ready') local(cache); else online();
  draw();
  if (video.caches.some(c => c.status === 'queued' || c.status === 'running')) watchCache();
}

// ---------- follows ----------
async function followsPage(id) {
  const input = el('input', { type: 'text', 'aria-label': 'UP 主', placeholder: 'UP 主的 UID 或空间链接', required: true });
  const list = el('div');
  const show = async () => {
    const rows = (await api('/api/follows')).filter(row => !row.mine);
    if (!sameRoute(id)) return false;
    list.replaceChildren(rows.length ? el('div', { class: 'list' }, rows.map(row => el('div', { class: 'item' },
      el('div', { class: 'grow' }, el('a', { href: `https://space.bilibili.com/${row.id}`, target: '_blank', rel: 'noopener noreferrer' }, row.name || `UID ${row.id}`),
        row.total ? el('span', { class: 'muted' }, ` · 已收录 ${row.stored} / 共 ${row.total}`) : (row.stored ? el('span', { class: 'muted' }, ` · ${row.stored} 个视频`) : null),
        el('div', { class: row.error && !row.refreshing ? 'error' : 'muted' }, row.refreshing ? '正在读取视频…' : row.error || `上次更新 ${new Date(row.checked * 1000).toLocaleString('zh-CN')}`)),
      row.has_more && action('加载更早', async () => { await api(`/api/follows/${row.id}/more`, 'POST'); toast('已开始读取更早的视频…'); if (await show()) poll(show, 2000); }),
      action('取消关注', async () => { await api(`/api/follows/${row.id}`, 'DELETE'); await show(); }, 'plain danger')))) : el('div', { class: 'empty' }, '还没有关注任何 UP 主。'));
    return rows.some(row => row.refreshing);
  };
  main.replaceChildren(
    el('h1', {}, '关注'),
    el('p', { class: 'muted' }, '这里只管理你关注的 UP 主；绑定自己的 B 站账号请前往 ', el('a', { class: 'link', href: '#/me/settings' }, '我的主页 · 设置'), '。'),
    form(el('form', { class: 'inline' }, input, el('button', { class: 'primary' }, '添加')), async () => {
      await api('/api/follows', 'POST', { uploader: input.value, mine: false });
      input.value = ''; if (await show()) poll(show, 2000);
    }),
    list,
  );
  if (await show()) poll(show, 2000);
}

// ---------- topics ----------
async function topicsPage(id) {
  const name = el('input', { type: 'text', 'aria-label': '主题名称', placeholder: '名称，如：数论', maxlength: 40, required: true });
  const words = el('input', { type: 'text', 'aria-label': '关键词', placeholder: '关键词，用逗号分隔；不填就用名称', maxlength: 500 });
  const hide = el('input', { type: 'checkbox' });
  const list = el('div');
  const show = async () => {
    const rows = await api('/api/topics');
    if (!sameRoute(id)) return;
    list.replaceChildren(rows.length ? el('div', { class: 'list' }, rows.map(row => el('div', { class: 'item' },
      el('div', { class: 'grow' }, row.name, row.hide ? el('span', { class: 'muted' }, ' · 屏蔽') : null, el('div', { class: 'muted' }, row.words.join('、'))),
      action('删除', async () => { await api(`/api/topics/${row.id}`, 'DELETE'); await show(); }, 'plain danger')))) : el('div', { class: 'empty' }, '还没有主题。'));
  };
  main.replaceChildren(el('h1', {}, '主题'), el('p', { class: 'muted' }, '标题、简介、分集名或 UP 主名里出现任一关键词，就算属于这个主题。首页可以按主题筛选；屏蔽的词只作用于关注的 UP 主。'),
    form(el('form', { class: 'inline' }, name, words, el('label', { class: 'check' }, hide, '屏蔽'), el('button', { class: 'primary' }, '添加')), async () => {
      await api('/api/topics', 'POST', { name: name.value, words: words.value, hide: hide.checked });
      name.value = words.value = ''; hide.checked = false; await show();
    }), list);
  await show();
}

// ---------- cache ----------
async function cachePage(id) {
  const samples = new Map();
  let saving = false, revision = 0;
  const setLimit = value => buttons.forEach((button, i) => {
    button.setAttribute('aria-pressed', String(i + 1 === value));
  });
  const buttons = [1, 2, 3, 4, 5].map(concurrency => el('button', {
    type: 'button',
    onclick: async event => {
      if (saving || event.currentTarget.getAttribute('aria-pressed') === 'true') return;
      saving = true;
      buttons.forEach(b => { b.disabled = true; });
      try {
        const saved = await api('/api/cache/concurrency', 'PUT', { concurrency });
        setLimit(saved.concurrency);
        if (sameRoute(id)) toast(`已设为同时缓存 ${saved.concurrency} 集`);
      } catch (error) {
        if (sameRoute(id)) toast(error.message);
      } finally {
        revision++;
        saving = false;
        buttons.forEach(b => { b.disabled = false; });
      }
    },
  }, `${concurrency} 集`));
  const usage = el('span', { class: 'muted' });
  const header = el('div', { class: 'head' }, el('h1', {}, '缓存'), usage);
  const controls = el('div', { class: 'row cache-limit' }, '同时缓存',
    el('div', { class: 'seg', role: 'group', 'aria-label': '同时缓存集数' }, buttons));
  const items = el('div');
  const transfer = row => {
    const key = `${row.bvid}/${row.page}`;
    if (row.status !== 'running') {
      samples.delete(key);
      return row.mesh_bytes > 0 ? ` · ChatMesh 传输 ${bytes(row.mesh_bytes)}` : '';
    }
    const now = performance.now(), prev = samples.get(key);
    samples.set(key, { time: now, size: row.size });
    if (!prev || now - prev.time < 500 || row.size <= prev.size) return '';
    return ` · ${((row.size - prev.size) * 1000 / (now - prev.time) / 1048576).toFixed(1)} MiB/s`;
  };
  const show = async () => {
    const before = revision;
    const data = await api('/api/cache');
    if (!sameRoute(id)) return false;
    if (!saving && before === revision) setLimit(data.concurrency);
    usage.textContent = `已用 ${bytes(data.used)}，共 ${bytes(data.quota)}（含预览稿）`;
    if (!header.isConnected) main.replaceChildren(header, controls, items);
    const names = { queued: '排队中', running: '正在缓存', ready: '已缓存', failed: '失败' };
    items.replaceChildren(
      data.items.length ? el('div', { class: 'list cache-list' }, data.items.map(row => el('div', { class: 'item' },
        el('a', { class: 'cover', href: watchLink(row.bvid, row.page), tabindex: '-1', 'aria-hidden': 'true' }, image(row.cover)),
        el('div', { class: 'grow' }, el('a', { class: 'title', href: watchLink(row.bvid, row.page) }, row.title), el('div', { class: 'muted' }, `${row.owner_name} · 第 ${row.page} 集 · ${names[row.status]}${row.size ? ` · ${bytes(row.size)}` : ''}${transfer(row)}`), row.error && el('div', { class: 'error' }, row.error)),
        row.status === 'ready' && el('a', { class: 'button', href: `/media/${row.bvid}/${row.page}/video?download=true` }, '下载'),
        action('删除', async () => { await api(`/api/cache/${row.bvid}/${row.page}`, 'DELETE'); await show(); }, 'plain danger')))) : el('div', { class: 'empty' }, '还没有缓存。播放视频时点“缓存到服务器”。'));
    return data.items.some(row => ['queued', 'running'].includes(row.status));
  };
  if (await show()) poll(show, 2000);
}

// ---------- drafts ----------
const BILI_UPLOAD = 'https://member.bilibili.com/platform/upload/video/frame';
const biliUpload = () => el('a', { class: 'button', href: BILI_UPLOAD, target: '_blank', rel: 'noopener noreferrer' }, '打开 B 站投稿页');
async function draftsPage(id) {
  const rows = await api('/api/drafts');
  if (!sameRoute(id)) return;
  main.replaceChildren(el('div', { class: 'head' }, el('h1', {}, '投稿'), el('div', { class: 'row' }, biliUpload(), el('a', { class: 'button primary', href: '#/draft/new' }, '新建预览'))),
    el('p', { class: 'muted' }, '预览稿只有你自己能看到。'),
    rows.length ? el('div', { class: 'grid' }, rows.map(draftCard)) : el('div', { class: 'empty' }, '还没有预览稿。'));
}
function uploadFile(path, file, onProgress) {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open('PUT', path);
    request.setRequestHeader('x-csrf-token', csrf);
    request.setRequestHeader('x-file-name', encodeURIComponent(file.name));
    request.setRequestHeader('content-type', 'application/octet-stream');
    request.upload.onprogress = event => event.lengthComputable && onProgress(event.loaded / event.total);
    request.onload = () => { if (request.status < 300) return resolve(); let text; try { text = JSON.parse(request.responseText).detail; } catch { /* not JSON */ } reject(new Error(typeof text === 'string' ? text : request.status === 413 ? '文件太大' : '上传失败，请重试')); };
    request.onerror = () => reject(new Error('网络中断，上传失败'));
    request.send(file);
  });
}
async function draftEditPage(id, draftId) {
  const draft = draftId === 'new' ? { title: '', description: '', tags: '' } : await api(`/api/drafts/${draftId}`);
  if (!sameRoute(id)) return;
  const title = el('input', { type: 'text', maxlength: 80, required: true }); title.value = draft.title;
  const description = el('textarea', { maxlength: 2000 }); description.value = draft.description;
  const tags = el('input', { type: 'text', maxlength: 300, placeholder: '用逗号分隔' }); tags.value = draft.tags;
  const video = el('input', { type: 'file', accept: '.mp4,.m4v,.mov,.webm' }), cover = el('input', { type: 'file', accept: '.jpg,.jpeg,.png,.webp' });
  const status = el('p', { class: 'muted', role: 'status' });
  const field = (label, node, hint) => el('label', { class: 'field' }, el('span', {}, label), node, hint && el('small', { class: 'muted' }, hint));
  let currentId = draft.id;
  const node = form(el('form', { class: 'panel' }, field('标题', title), field('视频', video, draft.video_name ? `已有：${draft.video_name}（${bytes(draft.size)}），选择新文件会替换` : 'mp4、mov、m4v 或 webm'), field('封面', cover, draft.cover ? '已有封面，选择新图片会替换' : 'jpg、png 或 webp'), field('简介', description), field('标签', tags), status, el('button', { class: 'primary' }, '保存并预览')), async () => {
    const body = { title: title.value.trim(), description: description.value, tags: tags.value };
    if (!body.title) throw new Error('请填写标题');
    if (currentId) await api(`/api/drafts/${currentId}`, 'PUT', body); else currentId = (await api('/api/drafts', 'POST', body)).id;
    try {
      if (cover.files[0]) { await uploadFile(`/api/drafts/${currentId}/cover`, cover.files[0], () => {}); cover.value = ''; }
      if (video.files[0]) await uploadFile(`/api/drafts/${currentId}/video`, video.files[0], p => { status.textContent = `正在上传视频 ${Math.round(p * 100)}%`; });
    } catch (error) { status.textContent = '文字已保存，文件没有上传完。'; throw error; }
    if (sameRoute(id)) location.hash = `#/draft/${currentId}`;
  });
  main.replaceChildren(el('div', { class: 'head' }, el('h1', {}, draft.id ? '编辑预览稿' : '新建预览'), biliUpload()), node);
}
async function draftPage(id, draftId) {
  const draft = await api(`/api/drafts/${draftId}`);
  if (!sameRoute(id)) return;
  document.title = `${draft.title} - 预览`;
  const box = el('div', { class: 'player' });
  const copy = (label, text) => text && action(label, async () => { await navigator.clipboard.writeText(text); toast('已复制'); });
  main.replaceChildren(el('div', { class: 'watch' },
    el('div', {}, draft.has_video ? box : el('div', { class: 'empty' }, '还没有上传视频。'),
      el('div', { class: 'info' }, el('h1', {}, draft.title), el('div', { class: 'muted' }, `预览稿 · 更新于 ${day(draft.updated)}`)),
      el('div', { class: 'description' }, draft.description), draft.tags && el('p', { class: 'muted' }, `标签：${draft.tags}`)),
    el('aside', {}, el('div', { class: 'panel' }, el('h2', {}, '预览稿'), el('p', { class: 'muted' }, '只有你自己能看到。满意后到 B 站投稿页发布，标题和简介可以从这里复制。'),
      el('div', { class: 'row' }, biliUpload(), copy('复制标题', draft.title), copy('复制简介', draft.description), copy('复制标签', draft.tags),
        draft.has_video && el('a', { class: 'button', href: `/drafts/${draft.id}/video?download=true` }, '下载视频'), el('a', { class: 'button', href: `#/draft/${draft.id}/edit` }, '编辑'),
        action('删除', async () => { if (!confirm(`删除预览稿“${draft.title}”？视频文件也会删除，不能恢复。`)) return; await api(`/api/drafts/${draft.id}`, 'DELETE'); location.hash = '#/drafts'; }, 'plain danger'))))));
  if (draft.has_video) localPlayer(box, { url: `/drafts/${draft.id}/video`, type: 'mp4', ...(draft.cover ? { poster: draft.cover } : {}) }, null);
}

// ---------- routing ----------
async function navigate() {
  const id = ++route;
  cleanup.forEach(run => run()); cleanup = [];
  const [name = '', a, b] = location.hash.replace(/^#\/?/, '').split('/');
  const group = { v: '', draft: 'drafts' }[name] ?? name;
  for (const link of document.querySelectorAll('nav a, #me')) {
    if (name !== 'v' && link.getAttribute('href') === `#/${group}`) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
  }
  document.title = 'ChatBili';
  main.replaceChildren(el('p', { class: 'muted' }, '正在加载…')); scrollTo(0, 0);
  try {
    if (name === 'v') await watchPage(id, a, b);
    else if (name === 'leisure') await leisurePage(id);
    else if (name === 'me') await spacePage(id, a);
    else if (name === 'feedback') await feedbackPage(id);
    else if (name === 'news') await newsPage(id);
    else if (name === 'follows') await followsPage(id);
    else if (name === 'topics') await topicsPage(id);
    else if (name === 'cache') await cachePage(id);
    else if (name === 'drafts') await draftsPage(id);
    else if (name === 'draft') await (a === 'new' || b === 'edit' ? draftEditPage(id, a) : draftPage(id, a));
    else await homePage(id);
  } catch (error) {
    if (sameRoute(id)) main.replaceChildren(el('div', { class: 'empty' }, el('p', { class: 'error' }, error.message), action('重试', navigate)));
  }
}
(async () => {
  const session = await fetch('/auth/session', { credentials: 'same-origin' }).then(r => r.json()).catch(() => ({}));
  csrf = session.csrf_token || ''; me = session.user || {};
  showAccount();
  const input = document.getElementById('add-input');
  form(document.getElementById('add'), async () => {
    const added = await api('/api/videos', 'POST', { target: input.value });
    input.value = ''; location.hash = watchLink(added.bvid, added.page);
  });
  document.getElementById('logout').addEventListener('click', async () => {
    await fetch('/auth/logout', { method: 'POST', headers: { 'x-csrf-token': csrf }, credentials: 'same-origin' });
    location.href = '/auth/';
  });
  addEventListener('hashchange', navigate);
  navigate();
  countUnread().catch(() => {});
  countLeisure().catch(() => {});
  setInterval(() => { if (!document.hidden) { countUnread().catch(() => {}); countLeisure().catch(() => {}); } }, 5 * 60 * 1000);
})();

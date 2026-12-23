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
async function api(path, method = 'GET', body) {
  const options = { method, credentials: 'same-origin', headers: {} };
  if (method !== 'GET') options.headers['x-csrf-token'] = csrf;
  if (body !== undefined) { options.headers['content-type'] = 'application/json'; options.body = JSON.stringify(body); }
  const response = await fetch(path, options);
  if (response.status === 401) { location.href = '/auth/?next=/'; throw new Error('请重新登录'); }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '操作失败，请重试');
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
  const search = el('input', { type: 'search', placeholder: '在标题和 UP 主里找', 'aria-label': '筛选视频' });
  search.value = filter.text;
  search.addEventListener('input', () => { filter.text = search.value; redraw(true); });
  const interests = topics.filter(t => !t.hide);
  return el('div', { class: 'chips' }, chip('全部', filter.topic === null, () => { filter.topic = null; }),
    interests.map(t => chip(t.name, filter.topic === t.id, () => { filter.topic = filter.topic === t.id ? null : t.id; })),
    chip('只看没看完的', filter.unseen, () => { filter.unseen = !filter.unseen; }), search, el('a', { class: 'muted', href: '#/topics' }, '设置主题'));
}
const passes = v => (filter.topic === null || v.topics.includes(filter.topic)) && (!filter.unseen || !v.done)
  && `${v.title} ${v.owner_name}`.toLowerCase().includes(filter.text.trim().toLowerCase());

const uploaderChar = name => (name || 'U').trim().slice(0, 1).toUpperCase();
const catalogText = (shown, u, filtering) => {
  if (!filtering && u.total && u.total > u.stored) return `已收录 ${u.stored} / 共 ${u.total} 个视频`;
  return `${shown} 个视频`;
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
    el('button', { type: 'button', onclick: () => { filter.pageLimit[key] = shownCount + step; redraw(true); } }, `显示更多（还有 ${left} 个）`),
    left > step && el('button', { type: 'button', class: 'plain', onclick: () => { filter.pageLimit[key] = totalCount; redraw(true); } }, '全部显示'));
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

  const moreBtn = (u, cls = '') => u.has_more && action(u.refreshing ? '正在加载更早视频…' : '加载更早视频', () => loadMore(u.id), cls);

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
        el('a', { class: 'button', href: `https://space.bilibili.com/${active.id}`, target: '_blank', rel: 'noopener noreferrer' }, 'B 站主页 ↗'),
        el('button', { type: 'button', onclick: () => pickUploader(null) }, '返回全部')));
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
            more && el('button', { type: 'button', class: 'plain', onclick: () => { if (u.videos.length > 24 && !expanded) { pickUploader(u.id); return; } if (filter.expanded.has(u.id)) filter.expanded.delete(u.id); else filter.expanded.add(u.id); redraw(true); } }, expanded ? '收起' : (u.videos.length > 24 ? `查看全部 (${u.videos.length})` : `展开全部 (${u.videos.length})`)),
            el('button', { type: 'button', class: 'plain', onclick: () => pickUploader(u.id) }, '只看 TA'),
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
    const refresh = action(data.refreshing ? '正在更新…' : '检查更新', async () => { await api('/api/refresh', 'POST'); poll(show, 1500); });
    if (data.refreshing) refresh.setAttribute('aria-busy', 'true');
    const [going, following, saved, mine] = [data.continue, data.following, data.saved, data.mine].map(list => list.filter(passes));
    const mineMore = (data.mine_accounts || []).find(a => a.has_more);
    const pendingLists = (data.leisure_lists || []).filter(l => l.counts && l.counts.pending > 0);
    setLeisureBadge(data.leisure_pending || 0);
    const leisureStrip = pendingLists.length ? el('div', { class: 'leisure-strip' },
      el('div', { class: 'grow' },
        el('strong', {}, '休闲专栏 · 个人推荐候选'),
        el('span', { class: 'muted' }, ` · ${pendingLists[0].title}（待筛选 ${data.leisure_pending} 个${pendingLists[0].counts.picked ? `，已选想看 ${pendingLists[0].counts.picked} 个` : ''}）`)),
      el('a', { class: 'button primary', href: '#/leisure' }, '去筛选 →')) : null;
    body.replaceChildren(...[
      leisureStrip,
      going.length ? section('继续看', going, '') : null,
      followingSection(data, following, filtering, none, refresh, loadMore, dismiss, draw),
      section('我挑的视频', saved, filtering ? none : watchFirst()),
      section('我的投稿', mine, filtering ? none : el('span', {}, '在 ', el('a', { class: 'link', href: '#/me/settings' }, '我的主页 · 设置'), ' 里绑定自己的 B 站账号，已发布的视频就会显示在这里。'),
        mineMore && action(mineMore.refreshing ? '正在加载…' : '加载更早投稿', () => loadMore(mineMore.id))),
    ].filter(Boolean));
  };
  if (await show()) poll(show, 3000);
}

// ---------- leisure / personal picks ----------
const leisureState = { listId: null, status: 'pending', tag: null, text: '', showNew: false, showAdd: false };
function setLeisureBadge(n) {
  const badge = document.getElementById('leisure-count');
  if (!badge) return;
  badge.textContent = n; badge.hidden = !n; badge.setAttribute('aria-label', `${n} 个待筛选`);
}
async function countLeisure() {
  const data = await api('/api/leisure');
  setLeisureBadge(data.pending_total || 0);
}
function pickCard(listId, item, onStatus, onRemove) {
  const link = watchLink(item.bvid, item.resume ? item.resume.page : 1);
  const statusLabel = { pending: '', picked: '已选想看', dismissed: '已取消' }[item.status] || '';
  const actions = [];
  if (item.status === 'pending') {
    actions.push(
      action('我想看', () => onStatus(item, 'picked'), 'primary'),
      action('取消', () => onStatus(item, 'dismissed'), 'plain danger'),
    );
  } else if (item.status === 'picked') {
    actions.push(
      el('a', { class: 'button primary', href: link }, '去观看'),
      action('移回待选', () => onStatus(item, 'pending'), ''),
      action('取消', () => onStatus(item, 'dismissed'), 'plain danger'),
    );
  } else {
    actions.push(
      action('恢复待选', () => onStatus(item, 'pending'), ''),
      action('我想看', () => onStatus(item, 'picked'), 'plain'),
      action('彻底移出', () => onRemove(item), 'plain danger'),
    );
  }
  return el('article', { class: `card pick-card status-${item.status}` },
    el('a', { class: 'cover', href: link, tabindex: '-1', 'aria-hidden': 'true' }, image(item.cover),
      (item.tag || statusLabel) && el('span', { class: `badge left${item.status === 'picked' ? ' ok' : ''}` }, item.status === 'picked' ? `✓ ${item.tag || statusLabel}` : item.tag),
      el('span', { class: 'badge' }, item.part_count > 1 ? `${item.part_count} 集 · ${clock(item.duration)}` : clock(item.duration))),
    el('a', { class: 'title', href: link }, item.title),
    el('div', { class: 'meta' },
      el('span', { class: 'muted' }, `${item.owner_name || 'B 站 UP 主'}${item.published ? ` · ${day(item.published)}` : ''}`),
      el('span', { class: 'bvid-wrap' },
        el('button', {
          type: 'button', class: 'bvid-chip', title: '点击复制 BV 号',
          onclick: async () => { try { await navigator.clipboard.writeText(item.bvid); toast(`已复制 ${item.bvid}`); } catch { toast(item.bvid); } },
        }, item.bvid),
        el('a', { class: 'muted link', href: `https://www.bilibili.com/video/${item.bvid}`, target: '_blank', rel: 'noopener noreferrer' }, 'B 站 ↗'))),
    item.note && el('div', { class: 'pick-note' }, item.note),
    el('div', { class: 'pick-actions' }, ...actions));
}
async function leisurePage(id) {
  document.title = '休闲专栏 - ChatBili';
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
      el('div', {},
        el('h1', {}, '休闲专栏'),
        el('p', { class: 'muted', style: 'margin:0' }, '个人推荐与临时候选清单：点「我想看」会自动加入「我挑的视频」，觉得不合适点「取消」即可筛选掉。')),
      el('button', { type: 'button', class: leisureState.showNew ? '' : 'primary', onclick: () => { leisureState.showNew = !leisureState.showNew; draw(); } }, leisureState.showNew ? '收起表单' : '+ 新建清单'));

    const newTitle = el('input', { type: 'text', placeholder: '清单名称，如：午休历史解说 / 每日推荐', maxlength: 80, required: true });
    const newSub = el('input', { type: 'text', placeholder: '简短说明（可选），如：15–45 分钟解说类，内容不重复', maxlength: 240 });
    const newForm = leisureState.showNew && form(el('form', { class: 'panel inline' }, newTitle, newSub, el('button', { class: 'primary' }, '创建临时清单')), async () => {
      const created = await api('/api/leisure/lists', 'POST', { title: newTitle.value.trim(), subtitle: newSub.value.trim(), temporary: true });
      leisureState.listId = created.id; leisureState.status = 'pending'; leisureState.tag = null; leisureState.showNew = false;
      toast('已创建候选清单');
      await load();
    });

    if (!lists.length) {
      main.replaceChildren(head, ...(newForm ? [newForm] : []), el('div', { class: 'empty' }, '还没有休闲候选清单。点右上角「+ 新建清单」即可创建，或让我把推荐视频直接放进来。'));
      return;
    }

    const listTabs = lists.length > 1 && el('div', { class: 'up-tabs', role: 'tablist', 'aria-label': '切换候选清单' }, lists.map(l => el('button', {
      type: 'button', role: 'tab', class: 'up-tab', 'aria-selected': String(l.id === active.id),
      onclick: () => { leisureState.listId = l.id; leisureState.tag = null; leisureState.status = l.counts.pending > 0 ? 'pending' : (l.counts.picked > 0 ? 'picked' : 'all'); draw(); },
    }, el('span', { class: 'up-name' }, l.title), el('span', { class: 'up-count' }, `${l.counts.pending}/${l.counts.total}`))));

    const c = active.counts;
    const banner = el('div', { class: 'up-banner' },
      el('div', { class: 'grow' },
        el('div', { class: 'row' },
          el('strong', {}, active.title),
          active.temporary && el('span', { class: 'pill' }, '临时清单'),
          el('span', { class: 'muted' }, `待筛选 ${c.pending} · 已选想看 ${c.picked} · 已取消 ${c.dismissed} · 共 ${c.total}`)),
        active.subtitle && el('div', { class: 'muted', style: 'margin-top:4px' }, active.subtitle)),
      el('div', { class: 'row' },
        el('button', { type: 'button', onclick: () => { leisureState.showAdd = !leisureState.showAdd; draw(); } }, leisureState.showAdd ? '收起导入' : '+ 批量导入 BV'),
        action('复制当前 BV', async () => {
          const q = leisureState.text.trim().toLowerCase();
          const cur = active.items.filter(item =>
            (leisureState.status === 'all' || item.status === leisureState.status)
            && (!leisureState.tag || item.tag === leisureState.tag)
            && (!q || `${item.title} ${item.owner_name} ${item.tag} ${item.note} ${item.bvid}`.toLowerCase().includes(q)));
          if (!cur.length) { toast('当前筛选下没有可复制的视频'); return; }
          const lines = cur.map(it => [it.bvid, it.tag, it.note || it.title].filter(Boolean).join(' | ')).join('\n');
          await navigator.clipboard.writeText(lines);
          toast(`已复制 ${cur.length} 条 BV 清单`);
        }, 'plain'),
        el('a', { class: 'button plain', href: `/api/leisure/lists/${active.id}/export?status=${encodeURIComponent(leisureState.status)}`, target: '_blank', rel: 'noopener noreferrer' }, 'JSON'),
        c.dismissed > 0 && action(`清空已取消 (${c.dismissed})`, async () => {
          await api(`/api/leisure/lists/${active.id}/dismissed`, 'DELETE');
          toast('已清空取消项');
          await load();
        }, 'plain'),
        action('删除此清单', async () => {
          if (!confirm(`删除临时清单「${active.title}」？\n你已选入「我挑的视频」的内容会保留。`)) return;
          await api(`/api/leisure/lists/${active.id}`, 'DELETE');
          leisureState.listId = null;
          toast('已删除清单');
          await load();
        }, 'plain danger')));

    const batchRaw = el('textarea', {
      placeholder: '批量粘贴 BV 号、B 站链接、Markdown 表格或 JSON（每行支持：BV号 | 分类 | 备注）',
      rows: 5, required: true,
    });
    const batchTag = el('input', { type: 'text', placeholder: '默认分类标签（可选，如：雍正王朝）', maxlength: 40 });
    const batchMin = el('input', { type: 'number', min: 0, max: 600, step: 1, placeholder: '最小时长(分)', style: 'max-width:130px' });
    const batchMax = el('input', { type: 'number', min: 0, max: 600, step: 1, placeholder: '最大时长(分)', style: 'max-width:130px' });
    const batchStatus = el('span', { class: 'muted', role: 'status' });
    const addForm = leisureState.showAdd && form(el('form', { class: 'panel batch-form' },
      el('div', { class: 'muted', style: 'margin-bottom:8px' }, '支持单条或一次粘贴多条：纯 BV 号 / 视频链接 / 「BV号 | 主题 | 备注」 / Markdown 表格 / JSON，自动去重并补全封面与时长。'),
      batchRaw,
      el('div', { class: 'row', style: 'margin-top:10px' }, batchTag, batchMin, batchMax, el('button', { class: 'primary' }, '批量导入'), batchStatus)), async () => {
      batchStatus.textContent = '正在读取 B 站信息并导入…';
      const payload = {
        raw: batchRaw.value,
        default_tag: batchTag.value.trim(),
        min_minutes: batchMin.value !== '' ? Number(batchMin.value) : null,
        max_minutes: batchMax.value !== '' ? Number(batchMax.value) : null,
      };
      const res = await api(`/api/leisure/lists/${active.id}/items/batch`, 'POST', payload);
      batchRaw.value = '';
      const msg = `导入完成：新增 ${res.added.length} 条` + (res.skipped.length ? `，按时长跳过 ${res.skipped.length} 条` : '') + (res.errors.length ? `，失败 ${res.errors.length} 条` : '');
      batchStatus.textContent = msg;
      toast(msg);
      await load();
    });

    const statuses = [['pending', `待筛选 ${c.pending}`], ['picked', `已选想看 ${c.picked}`], ['all', `全部 ${c.total}`], ['dismissed', `已取消 ${c.dismissed}`]];
    const statusSeg = el('div', { class: 'seg', role: 'group', 'aria-label': '按筛选状态查看' },
      statuses.map(([key, label]) => el('button', {
        type: 'button', 'aria-pressed': String(leisureState.status === key),
        onclick: () => { leisureState.status = key; draw(); },
      }, label)));

    const tagCounts = new Map();
    for (const item of active.items) {
      if (item.tag) tagCounts.set(item.tag, (tagCounts.get(item.tag) || 0) + 1);
    }
    if (leisureState.tag && !tagCounts.has(leisureState.tag)) leisureState.tag = null;

    const search = el('input', { type: 'search', placeholder: '在标题、UP 主和备注里找', 'aria-label': '搜索候选视频' });
    search.value = leisureState.text;
    search.addEventListener('input', () => { leisureState.text = search.value; renderGrid(); });

    const chip = (label, on, onclick) => el('button', { type: 'button', 'aria-pressed': String(on), onclick }, label);
    const bar = el('div', { class: 'chips' },
      statusSeg,
      tagCounts.size > 1 && chip('全部主题', leisureState.tag === null, () => { leisureState.tag = null; draw(); }),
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
      toast(nextStatus === 'picked' ? '已加入「我想看」并同步到「我挑的视频」' : nextStatus === 'dismissed' ? '已取消（可在「已取消」中恢复）' : '已移回待筛选');
      draw();
    };
    const onRemove = async item => {
      await api(`/api/leisure/lists/${active.id}/items/${item.bvid}`, 'DELETE');
      toast('已从清单移出');
      await load();
    };

    const renderGrid = () => {
      const q = leisureState.text.trim().toLowerCase();
      const shown = active.items.filter(item =>
        (leisureState.status === 'all' || item.status === leisureState.status)
        && (!leisureState.tag || item.tag === leisureState.tag)
        && (!q || `${item.title} ${item.owner_name} ${item.tag} ${item.note} ${item.bvid}`.toLowerCase().includes(q)));
      const emptyMsg = leisureState.status === 'pending'
        ? (c.total ? '当前清单已全部筛选完！可以切换到「已选想看」开看，或删除此临时清单。' : '清单里还没有候选视频。')
        : leisureState.status === 'picked'
          ? '还没有选中的视频，在「待筛选」里点「我想看」即可加入。'
          : leisureState.status === 'dismissed'
            ? '没有取消的视频。'
            : '没有符合筛选条件的视频。';
      gridWrap.replaceChildren(shown.length
        ? el('div', { class: 'grid pick-grid' }, shown.map(item => pickCard(active.id, item, onStatus, onRemove)))
        : el('div', { class: 'empty' }, emptyMsg));
    };
    renderGrid();
    main.replaceChildren(head, ...(newForm ? [newForm] : []), ...(listTabs ? [listTabs] : []), banner, ...(addForm ? [addForm] : []), bar, gridWrap);
  };
  await load();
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
function spaceSettings(data, show) {
  const name = el('input', { type: 'text', 'aria-label': '昵称', maxlength: 40, required: true }); name.value = me.display_name || '';
  const uid = el('input', { type: 'text', 'aria-label': 'B 站 UID', placeholder: 'UID 或空间链接（space.bilibili.com/…）', required: true });
  return [
    el('section', {}, el('div', { class: 'head' }, el('h2', {}, '我的 B 站账号')), el('p', { class: 'muted' }, '在这里管理自己的 B 站账号（当前填 UID 只读公开投稿，后续可接入 B 站扫码鉴权）。公开投稿会显示在“投稿”和首页“我的投稿”里。'),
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
  const show = async quiet => {
    const data = await api('/api/me');
    if (!sameRoute(id)) return false;
    if (tab === 'settings' && quiet && main.contains(document.activeElement) && document.activeElement.tagName === 'INPUT') return true;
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
      settings: () => spaceSettings(data, show),
      dismissed: () => [grid(data.dismissed, v => card(v, drop('dismissed', 'DELETE'), { label: '恢复' }), '没有标为不感兴趣的视频。')],
    };
    const counts = { uploads: data.uploads.length + data.drafts.length, saved: data.saved.length, history: data.history.length, dismissed: data.dismissed.length };
    main.replaceChildren(
      el('div', { class: 'panel space' }, el('span', { class: 'avatar big', 'aria-hidden': 'true' }, initial()),
        el('div', { class: 'who' }, el('h1', {}, me.display_name || '我的主页'),
          el('div', { class: 'muted' }, data.accounts.length ? ['B 站账号：', data.accounts.flatMap((a, n) => [n ? '、' : '', el('a', { class: 'link', href: `https://space.bilibili.com/${a.id}`, target: '_blank', rel: 'noopener noreferrer' }, a.name || `UID ${a.id}`)])] : '未绑定 B 站账号')),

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
function localPlayer(box, options, danmaku) {
  const holder = el('div'); box.replaceChildren(holder);
  const plugins = danmaku && window.artplayerPluginDanmuku ? [window.artplayerPluginDanmuku({ danmuku: danmaku, emitter: false, speed: 7, opacity: 0.85 })] : [];
  const art = new window.Artplayer({ container: holder, lang: 'zh-cn', setting: true, playbackRate: true, fullscreen: true, fullscreenWeb: true, pip: true, hotkey: true, theme: '#00aeec', plugins, ...options });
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
  const box = el('div', { class: 'player' }), controls = el('div'), done = el('div');
  const cacheOf = () => video.caches.find(c => c.page === page);
  const progress = () => video.progress.find(p => p.page === page);
  const saveProgress = (position, finished) => api(`/api/videos/${bvid}/${page}/progress`, 'PUT', { position, done: finished });
  let mode = '';

  const online = () => {
    mode = 'online';
    const query = new URLSearchParams({ bvid, p: page, autoplay: 0 });
    box.replaceChildren(el('iframe', { src: `https://player.bilibili.com/player.html?${query}`, title: video.title, allow: 'fullscreen; autoplay; encrypted-media', allowfullscreen: true }));
  };
  const local = cache => {
    mode = 'local';
    const start = progress();
    let sent = 0;
    const base = `/media/${bvid}/${page}`;
    const art = localPlayer(box, { url: `${base}/video`, type: 'mp4', poster: video.cover }, cache.has_danmaku ? `${base}/danmaku.xml` : null);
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
    let state;
    if (!cache) state = [action('缓存到服务器', async () => { await api(`/api/cache/${bvid}/${page}`, 'POST'); await reload(); watchCache(); }, 'primary'), el('span', { class: 'muted' }, '缓存后可以续播和下载，弹幕也会存下来')];
    else if (cache.status === 'ready') state = [
      mode === 'online' && action('播放缓存', async () => { local(cache); draw(); }, 'primary'),
      mode === 'local' && action('改为在线播放', async () => { cleanup.forEach(run => run()); cleanup = []; online(); draw(); }),
      el('a', { class: 'button', href: `/media/${bvid}/${page}/video?download=true` }, '下载'),
      action('同步弹幕', async () => { const result = await api(`/api/cache/${bvid}/${page}/danmaku`, 'POST'); toast(`已同步 ${result.count} 条弹幕`); await reload(); if (mode === 'local') { cleanup.forEach(run => run()); cleanup = []; local(cacheOf()); } }),
      el('span', { class: 'muted' }, [cache.height && `${cache.height}P`, bytes(cache.size)].filter(Boolean).join(' · ')), remove('删除缓存')];
    else if (cache.status === 'failed') state = [action('重试缓存', async () => { await api(`/api/cache/${bvid}/${page}`, 'POST'); await reload(); watchCache(); }), remove('移除'), el('span', { class: 'error' }, `缓存失败：${cache.error || '未知原因'}`)];
    else state = [el('span', {}, cache.status === 'queued' ? '缓存排队中' : `正在缓存，已下载 ${bytes(cache.size)}`), remove('取消')];
    controls.replaceChildren(el('div', { class: 'row' }, ...state.filter(Boolean)));
    done.replaceChildren(el('div', { class: 'row' },
      action(finished ? '标为未看完' : '标为看完', async () => { await saveProgress(finished ? 0 : part.duration, !finished); await reload(); }),
      action(video.saved ? '移出我挑的视频' : '加入我挑的视频', async () => { await api(`/api/videos/${bvid}/saved`, video.saved ? 'DELETE' : 'PUT'); await reload(); }),
      !video.followed && action('关注这位 UP 主', async () => { await api('/api/follows', 'POST', { uploader: String(video.owner_id) }); await reload(); toast('已关注'); }),
      el('a', { class: 'button', href: `https://www.bilibili.com/video/${bvid}?p=${page}`, target: '_blank', rel: 'noopener noreferrer' }, '在 B 站打开')));
  }
  let polling = false;
  function watchCache() {
    if (polling) return; polling = true;
    const busy = () => ['queued', 'running'].includes((cacheOf() || {}).status);
    poll(async () => { await reload(); const again = busy(); if (!again) polling = false; return again; }, 1500);
  }
  const finishedPages = new Set(video.progress.filter(p => p.done).map(p => p.page));
  main.replaceChildren(el('div', { class: 'watch' },
    el('div', {}, box, el('div', { class: 'info' }, el('h1', {}, video.title),
      el('div', { class: 'muted' }, el('a', { href: `https://space.bilibili.com/${video.owner_id}`, target: '_blank', rel: 'noopener noreferrer' }, video.owner_name), ` · ${day(video.published)} · ${clock(part.duration)}`)),
      controls, el('p'), done, video.description && el('div', { class: 'description' }, video.description)),
    el('aside', {}, el('div', { class: 'panel' }, el('h2', {}, video.parts.length > 1 ? `选集（${video.parts.length}）` : '本视频'),
      el('div', { class: 'parts' }, video.parts.map(p => el('a', { href: watchLink(bvid, p.page), 'aria-current': p.page === page && 'true', title: p.title },
        el('span', {}, `${finishedPages.has(p.page) ? '✓ ' : ''}${p.page}. ${p.title}`), el('span', { class: 'muted' }, clock(p.duration)))))))));
  const cache = cacheOf();
  if (cache && cache.status === 'ready') local(cache); else online();
  draw();
  if (cache && ['queued', 'running'].includes(cache.status)) watchCache();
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
  const show = async () => {
    const data = await api('/api/cache');
    if (!sameRoute(id)) return false;
    const names = { queued: '排队中', running: '正在缓存', ready: '已缓存', failed: '失败' };
    main.replaceChildren(el('div', { class: 'head' }, el('h1', {}, '缓存'), el('span', { class: 'muted' }, `已用 ${bytes(data.used)}，共 ${bytes(data.quota)}（含预览稿）`)),
      data.items.length ? el('div', { class: 'list' }, data.items.map(row => el('div', { class: 'item' },
        el('a', { class: 'cover', href: watchLink(row.bvid, row.page), tabindex: '-1', 'aria-hidden': 'true' }, image(row.cover)),
        el('div', { class: 'grow' }, el('a', { class: 'title', href: watchLink(row.bvid, row.page) }, row.title), el('div', { class: 'muted' }, `${row.owner_name} · 第 ${row.page} 集 · ${names[row.status]}${row.size ? ` · ${bytes(row.size)}` : ''}`), row.error && el('div', { class: 'error' }, row.error)),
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

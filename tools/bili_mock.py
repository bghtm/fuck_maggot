"""B 站评论区（Web Components + 多层 Shadow DOM）自测页。

★ 结构必须和线上一致，否则「本地全绿、真实页面全红」。
真实页面（2026-12，用户从 DevTools 抄回来的路径）：

    #commentapp > bili-comments(shadow) > #feed
      > bili-comment-thread-renderer(shadow)
        > bili-comment-renderer#comment(shadow)          ← 顶层评论
            > #header / #content > bili-rich-text(shadow) > #contents > span
        > div > bili-comment-replies-renderer(shadow)     ← 楼中楼容器
            > div > div > bili-comment-reply-renderer(shadow)   ← 楼中楼单条
                > div > div[1] > bili-rich-text(shadow) > p > span

要命的四点：
  1. 正文只在 bili-rich-text 的 shadowRoot 里，外层 #content 的
     textContent / innerText 都是空字符串（实测 Edge 158）。
  2. 楼中楼用的是**另一个标签** bili-comment-reply-renderer，
     只收 bili-comment-renderer 的话楼中楼一条都进不来。
  3. 楼中楼的正文外层没有 #content，rich 的影子里是 p > span。
  4. 以前这里把 `<bili-rich-text>正文</bili-rich-text>` 放在 light DOM，
     所以本地一直能过、真实页面一条都取不到正文。
"""

BILI_MOCK = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>B站测试页</title>
<style>
  body{background:#17181a;color:#e6e8eb;font:14px/1.6 system-ui,"Microsoft YaHei",sans-serif;margin:0;padding:20px}
  #header{padding:8px 0;color:#888}
  .wrap{max-width:860px;margin:0 auto}
  bili-comment-renderer{display:block;padding:12px 0;border-bottom:1px solid #2a2c30}
  bili-comment-reply-renderer{display:block;padding:8px 0 8px 28px;border-top:1px dashed #2a2c30}
</style></head>
<body>
<div class="wrap">
  <div id="header">自测页：模拟 B 站评论区（bili-comments + 多层 shadow DOM + 楼中楼）</div>
  <div id="commentapp"><bili-comments></bili-comments></div>
</div>
<script>
(function(){
  const host = document.querySelector('bili-comments');
  const root = host.attachShadow({mode:'open'});
  root.innerHTML = '<div id="feed"></div>';
  const feed = root.querySelector('#feed');

  // 昵称 + 头像（和线上一样再套一层 bili-comment-user-info 的 shadow）
  // ★ 等级图标是个 <img>，而且**排在头像前面** —— 真机上就是这样，
  //   取头像时如果兜底写成「任何 img」，拿到的就是这个 level_6.svg。
  function makeHeader(name, uid, avatar, time){
    const header = document.createElement('div');
    header.id = 'header';
    const info = document.createElement('bili-comment-user-info');
    const is = info.attachShadow({mode:'open'});
    is.innerHTML =
      '<img class="level-icon" src="//i0.hdslb.com/bfs/seed/jinkela/short/webui/user-profile/img/level_6.svg">' +
      '<a href="https://space.bilibili.com/' + uid + '" id="user-name">' + name + '</a>' +
      '<span id="user-avatar"><img src="' + avatar + '"></span>';
    header.appendChild(info);
    const pub = document.createElement('span');
    pub.id = 'pubdate';
    pub.textContent = time;
    header.appendChild(pub);
    return header;
  }

  // 正文：只有 bili-rich-text 这个空壳，文字全在它的 shadow 里
  function makeRich(parts, shape){
    const rich = document.createElement('bili-rich-text');
    const rs = rich.attachShadow({mode:'open'});
    const inner = parts.map(function(t){ return '<span>' + t + '</span>'; }).join('');
    rs.innerHTML = shape === 'p'
      ? '<p>' + inner + '</p>'
      : '<div id="contents"><p>' + inner + '</p></div>';
    return rich;
  }

  // 顶层评论：thread-renderer > bili-comment-renderer#comment > #content > bili-rich-text
  function makeComment(name, uid, parts, id, time, avatar){
    const renderer = document.createElement('bili-comment-renderer');
    renderer.id = 'comment';
    if (id) renderer.setAttribute('data-id', id);
    const s = renderer.attachShadow({mode:'open'});
    s.appendChild(makeHeader(name, uid, avatar, time));
    const content = document.createElement('div');
    content.id = 'content';
    content.appendChild(makeRich(parts, 'contents'));
    s.appendChild(content);
    const footer = document.createElement('div');
    footer.id = 'footer';
    footer.innerHTML = '<span>回复</span><span>点赞</span>';
    s.appendChild(footer);
    return renderer;
  }

  // 楼中楼单条：bili-comment-reply-renderer > div > div[1] > bili-rich-text > shadow > p > span
  function makeReply(name, uid, parts, id, time, avatar){
    const renderer = document.createElement('bili-comment-reply-renderer');
    if (id) renderer.setAttribute('data-id', id);
    const s = renderer.attachShadow({mode:'open'});
    const wrap = document.createElement('div');
    wrap.appendChild(makeHeader(name, uid, avatar, time));
    const view = document.createElement('div');
    view.appendChild(makeRich(parts, 'p'));   // ★ 楼中楼没有 #content，正文直接 p > span
    wrap.appendChild(view);
    s.appendChild(wrap);
    return renderer;
  }

  // 楼中楼容器：bili-comment-replies-renderer 自己也有 shadow
  function makeReplies(replies){
    const box = document.createElement('bili-comment-replies-renderer');
    const bs = box.attachShadow({mode:'open'});
    const outer = document.createElement('div');
    const inner = document.createElement('div');
    for (const r of replies) {
      inner.appendChild(makeReply(r[0], r[1], r[2], r[3],
        '2026-12-01 11:00:00', '//i0.hdslb.com/bfs/face/sub.jpg'));
    }
    outer.appendChild(inner);
    bs.appendChild(outer);
    return box;
  }

  function makeThread(name, uid, parts, id, time, avatar, replies){
    const thread = document.createElement('bili-comment-thread-renderer');
    const ts = thread.attachShadow({mode:'open'});
    ts.appendChild(makeComment(name, uid, parts, id, time, avatar));
    if (replies && replies.length) {
      const holder = document.createElement('div');
      holder.appendChild(makeReplies(replies));
      ts.appendChild(holder);
    }
    return thread;
  }

  feed.appendChild(makeThread('坏人', '9527', ['跨畜就是该阉，', '去死'], '1900001',
    '2026-11-30 12:00:00', '//i0.hdslb.com/bfs/face/bad.jpg',
    [['楼中楼帮腔', '9530', ['+1 说得对'], '1900011'],
     ['楼中楼骂人', '9531', ['跨畜差不多得了，', '去死吧'], '1900012']]));
  feed.appendChild(makeThread('好人', '9528', ['谢谢分享，学到了'], '1900002',
    '2026-12-01 09:00:00', '//i0.hdslb.com/bfs/face/nice.jpg'));
  feed.appendChild(makeThread('误称哥', '9529', ['你就是个男的，别装了'], '1900003',
    '2026-12-01 10:00:00', '//i0.hdslb.com/bfs/face/x.jpg'));
  feed.appendChild(makeThread('底线哥', '9532', ['只要不叛国就行，别的都好说'], '1900004',
    '2026-12-01 12:00:00', '//i0.hdslb.com/bfs/face/line.jpg',
    [['楼中楼复读', '9533', ['不反华就行'], '1900013']]));
})();
</script>
</body></html>
"""

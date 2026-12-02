"""B 站评论区（Web Components + 多层 Shadow DOM）自测页。

★ 结构必须和线上一致，否则「本地全绿、真实页面全红」：
真实页面的层级是

    #commentapp > bili-comments(shadow) > #feed
      > bili-comment-thread-renderer(shadow)
        > bili-comment-renderer#comment(shadow)
          > #header / #content > bili-rich-text(shadow) > #contents > span

两个要命的点：
  1. 正文只在 bili-rich-text 的 shadowRoot 里，外层 #content 的
     textContent / innerText 都是空字符串（实测 Edge 158）。
  2. 楼中楼是「兄弟」的 bili-comment-renderer，不在父评论的正文里。
以前这里把 `<bili-rich-text>正文</bili-rich-text>` 直接放在 light DOM，
所以本地一直能过、真实页面一条都取不到正文。
"""

BILI_MOCK = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>B站测试页</title>
<style>
  body{background:#17181a;color:#e6e8eb;font:14px/1.6 system-ui,"Microsoft YaHei",sans-serif;margin:0;padding:20px}
  #header{padding:8px 0;color:#888}
  .wrap{max-width:860px;margin:0 auto}
  bili-comment-renderer{display:block;padding:12px 0;border-bottom:1px solid #2a2c30}
</style></head>
<body>
<div class="wrap">
  <div id="header">自测页：模拟 B 站评论区（bili-comments + 多层 shadow DOM）</div>
  <div id="commentapp"><bili-comments></bili-comments></div>
</div>
<script>
(function(){
  const host = document.querySelector('bili-comments');
  const root = host.attachShadow({mode:'open'});
  root.innerHTML = '<div id="feed"></div>';
  const feed = root.querySelector('#feed');

  // 一条评论：thread-renderer > renderer#comment > #content > bili-rich-text > #contents
  function makeComment(name, uid, parts, id, time, avatar){
    const renderer = document.createElement('bili-comment-renderer');
    renderer.id = 'comment';
    if (id) renderer.setAttribute('data-id', id);
    const s = renderer.attachShadow({mode:'open'});

    const header = document.createElement('div');
    header.id = 'header';
    const info = document.createElement('bili-comment-user-info');
    const is = info.attachShadow({mode:'open'});
    is.innerHTML = '<a href="https://space.bilibili.com/' + uid + '" id="user-name">' + name + '</a>' +
      '<span id="user-avatar"><img src="' + avatar + '"></span>';
    header.appendChild(info);
    const pub = document.createElement('span');
    pub.id = 'pubdate';
    pub.textContent = time;
    header.appendChild(pub);
    s.appendChild(header);

    // 正文：外层 #content 里只有 bili-rich-text 这个空壳
    const content = document.createElement('div');
    content.id = 'content';
    const rich = document.createElement('bili-rich-text');
    content.appendChild(rich);
    s.appendChild(content);
    const rs = rich.attachShadow({mode:'open'});
    rs.innerHTML = '<div id="contents">' +
      parts.map(function(t){ return '<span>' + t + '</span>'; }).join('') + '</div>';

    const footer = document.createElement('div');
    footer.id = 'footer';
    footer.innerHTML = '<span>回复</span><span>点赞</span>';
    s.appendChild(footer);
    return renderer;
  }

  function makeThread(name, uid, parts, id, time, avatar, replies){
    const thread = document.createElement('bili-comment-thread-renderer');
    const ts = thread.attachShadow({mode:'open'});
    ts.appendChild(makeComment(name, uid, parts, id, time, avatar));
    if (replies && replies.length) {
      const box = document.createElement('div');
      box.id = 'sub-replies';
      for (const r of replies) {
        box.appendChild(makeComment(r[0], r[1], r[2], r[3], '2026-12-01 11:00:00',
          '//i0.hdslb.com/bfs/face/sub.jpg'));
      }
      ts.appendChild(box);
    }
    return thread;
  }

  feed.appendChild(makeThread('坏人', '9527', ['跨畜就是该阉，', '去死'], '1900001',
    '2026-11-30 12:00:00', '//i0.hdslb.com/bfs/face/bad.jpg',
    [['楼中楼帮腔', '9530', ['+1 说得对'], '1900011']]));
  feed.appendChild(makeThread('好人', '9528', ['谢谢分享，学到了'], '1900002',
    '2026-12-01 09:00:00', '//i0.hdslb.com/bfs/face/nice.jpg'));
  feed.appendChild(makeThread('误称哥', '9529', ['你就是个男的，别装了'], '1900003',
    '2026-12-01 10:00:00', '//i0.hdslb.com/bfs/face/x.jpg'));
})();
</script>
</body></html>
"""

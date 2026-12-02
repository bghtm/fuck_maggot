"""B 站评论区（Web Components + Shadow DOM）自测页。"""

BILI_MOCK = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>B站测试页</title>
<style>
  body{background:#17181a;color:#e6e8eb;font:14px/1.6 system-ui,"Microsoft YaHei",sans-serif;margin:0;padding:20px}
  #header{padding:8px 0;color:#888}
  .wrap{max-width:860px;margin:0 auto}
</style></head>
<body>
<div class="wrap">
  <div id="header">自测页：模拟 B 站评论区（bili-comments + shadow DOM）</div>
  <bili-comments></bili-comments>
</div>
<script>
(function(){
  const host = document.querySelector('bili-comments');
  const root = host.attachShadow({mode:'open'});

  function makeComment(name, uid, text, id, time, avatar){
    const renderer = document.createElement('bili-comment-renderer');
    renderer.setAttribute('data-id', id);
    const s = renderer.attachShadow({mode:'open'});
    s.innerHTML = `
      <div id="header">
        <div class="user-info">
          <a href="https://space.bilibili.com/${uid}"><img class="avatar" src="${avatar}"></a>
          <a href="https://space.bilibili.com/${uid}" id="user-name">${name}</a>
          <span id="pubdate">${time}</span>
        </div>
      </div>
      <div id="content"><bili-rich-text>${text}</bili-rich-text></div>`;
    return renderer;
  }

  root.appendChild(makeComment('坏人', '9527', '跨畜就是该阉，去死', '1900001',
    '2026-11-30 12:00:00', '//i0.hdslb.com/bfs/face/bad.jpg'));
  root.appendChild(makeComment('好人', '9528', '谢谢分享，学到了', '1900002',
    '2026-12-01 09:00:00', '//i0.hdslb.com/bfs/face/nice.jpg'));
  root.appendChild(makeComment('误称哥', '9529', '你就是个男的，别装了', '1900003',
    '2026-12-01 10:00:00', '//i0.hdslb.com/bfs/face/x.jpg'));
})();
</script>
</body></html>
"""

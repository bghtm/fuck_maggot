/* 蛆除打辱 · 浏览器扩展的内容脚本
 *
 * 由 extension/manifest.json 作为 content script 注入 x.com / twitter.com。
 *   - 词表在下面的 LEXICON 块里，由 tools/gen_js_lexicon.py 从 Python 侧生成
 *   - 版本号在 SCRIPT_VERSION；manifest.json 的 version 由 tools/install_extension.py 同步
 *   - shim.js 会先注入，补上 GM_getValue / GM_setValue（存 localStorage）
 *
 * 它做什么：
 *   在通知页 / 推文页盯着 DOM，给每条推文打分、把分数和标签画在作者那一行、
 *   命中的词打码，并把内容往本机软件送（软件没开就只本地显示）。
 *
 * 它不做什么：
 *   不发任何写请求（不拉黑 / 不举报），不读 cookie，不上传别的地方。
 *
 * 为什么用 fetch 而不是 GM_xmlhttpRequest：
 *   扩展里没有 GM_*；本机服务对 x.com 放行了 CORS，所以直接用 fetch。
 */

/*
 * 它做什么：
 *   在通知页 / 推文回复页盯着 DOM，发现新卡片就收集，每 5 秒左右往本地软件送一次。
 *   你只要把界面开着，新通知会自己出现在列表里。
 *
 * 它不做什么：
 *   不发任何写请求（不 block / 不 mute / 不举报），不读 cookie，不上传别的地方。
 *   第一次用要填一次「端口 + 口令」——界面启动时会在终端里打印，默认 8765 / maggot-local。
 *
 * 为什么用 GM_xmlhttpRequest 而不是 fetch：
 *   x.com 的 CSP 会拦掉页面里往 127.0.0.1 的 fetch。GM_ 请求不受页面 CSP 限制。
 */

(function () {
  'use strict';

  const PANEL_ID = 'fuck-maggot-panel';
// ==MAGGOT-LEXICON-START==
// 这段由 tools/gen_js_lexicon.py 自动生成，别手改；改词表后重跑它。
// 共 107 条（来源：lexicon.toml 或内置默认）
const LEXICON = [
  {"i":"zh.kuachu","c":"transphobia","t":"harassment","k":"substring","p":"跨畜","w":5.0,"l":"顺蛆"},
  {"i":"zh.kuachu.div","c":"transphobia","t":"harassment","k":"regex","p":"跨\\s*[÷➗／/]","w":4.0,"l":"顺蛆"},
  {"i":"zh.nande","c":"transphobia","t":"harassment","k":"substring","p":"男的","w":1.5,"l":"顺蛆","m":1},
  {"i":"zh.nishinande","c":"transphobia","t":"harassment","k":"regex","p":"(?:你|妳|您)(?:就|本来|其实|明明|才|根本|说到底)?(?:是|就是|还是)(?:个|一个)?(?:男的|男人|公的|爷们)","w":4.5,"l":"顺蛆"},
  {"i":"zh.tashinande","c":"transphobia","t":"harassment","k":"regex","p":"(?:他|她)(?:就|本来|其实|明明|才|根本|说到底)?(?:是|就是|还是)(?:个|一个)?(?:男的|男人)","w":3.0,"l":"顺蛆"},
  {"i":"zh.yongyuanshinande","c":"transphobia","t":"harassment","k":"regex","p":"(?:永远|一辈子|天生|生来|打出生|到死|死了也)(?:都|就|也)?(?:是|就是|只能当|改不了当)(?:个|一个)?(?:男的|男人|公的|爷们)","w":5.0,"l":"顺蛆"},
  {"i":"zh.bianbuchengnvren","c":"transphobia","t":"harassment","k":"regex","p":"(?:男的|男人|男生|公的|爷们)?.{0,4}(?:永远|根本|从来|这辈子|一辈子)?(?:也)?(?:变不了|变不成|成不了|当不了|做不了)(?:真正的|真真正正的|一个真正的|一个真的)?(?:女人|女的|女性|娘们)","w":5.0,"l":"顺蛆"},
  {"i":"zh.bukenengnvren","c":"transphobia","t":"harassment","k":"regex","p":"(?:永远|根本|从根上|生理上)?(?:不可能|不能|别想|休想)(?:再)?(?:变成|成为|做成|当上|当|变|是)(?:真正的|真真正正的|一个真正的|一个真的)?(?:女人|女性|女的)(?!主义者|主义|权益|权利)","w":5.0,"l":"顺蛆"},
  {"i":"zh.gaibuliaoxingbie","c":"transphobia","t":"harassment","k":"regex","p":"(?:改不了|改不掉|变不了)(?:性别|染色体|基因|生理性别)","w":4.0,"l":"顺蛆"},
  {"i":"zh.zhuangnv","c":"transphobia","t":"harassment","k":"regex","p":"(?:装|扮|假扮)(?:女的|女人|女装)","w":3.0,"l":"顺蛆"},
  {"i":"zh.yanhuo","c":"transphobia","t":"harassment","k":"substring","p":"阉货","w":4.5,"l":"顺蛆"},
  {"i":"zh.renyao","c":"transphobia","t":"harassment","k":"substring","p":"人妖","w":4.0,"l":"顺蛆"},
  {"i":"zh.sibiantai","c":"transphobia","t":"harassment","k":"substring","p":"死变态","w":3.0,"l":"顺蛆"},
  {"i":"zh.zhengchangren","c":"transphobia","t":"harassment","k":"substring","p":"正常人都不会","w":2.0,"l":"顺蛆"},
  {"i":"zh.yan.regex","c":"transphobia","t":"harassment","k":"regex","p":"(?:阉|骟)(?:了|掉|割|货)","w":3.0,"l":"顺蛆"},
  {"i":"zh.xinlijibing","c":"transphobia","t":"harassment","k":"substring","p":"心理疾病","w":1.5,"l":"顺蛆"},
  {"i":"zh.jingshenbing","c":"transphobia","t":"harassment","k":"substring","p":"精神病","w":1.0,"l":"顺蛆"},
  {"i":"zh.nanbannv","c":"transphobia","t":"harassment","k":"substring","p":"男扮女装","w":1.0,"l":"顺蛆"},
  {"i":"zh.kua.pinyin","c":"transphobia","t":"harassment","k":"regex","p":"跨\\s*ch[uù]","w":4.5,"l":"顺蛆"},
  {"i":"zh.kua.suffix","c":"transphobia","t":"harassment","k":"regex","p":"跨(?:蛆|子|牲|➗|÷)","w":4.5,"l":"顺蛆"},
  {"i":"zh.kuaqu","c":"transphobia","t":"harassment","k":"substring","p":"跨区","w":4.5,"l":"顺蛆"},
  {"i":"zh.kuachu2","c":"transphobia","t":"harassment","k":"substring","p":"跨出","w":4.5,"l":"顺蛆"},
  {"i":"slur.sima","c":"slur","t":"harassment","k":"substring","p":"死妈","w":4.5,"l":"仇恨"},
  {"i":"slur.biaozi","c":"slur","t":"harassment","k":"substring","p":"婊子","w":4.5,"l":"仇恨"},
  {"i":"slur.shabi","c":"slur","t":"harassment","k":"regex","p":"傻\\s*[b逼比]{1,2}","w":4.0,"l":"仇恨"},
  {"i":"slur.shab","c":"slur","t":"harassment","k":"regex","p":"啥\\s*[b逼比]","w":3.5,"l":"仇恨"},
  {"i":"slur.naozihuai","c":"slur","t":"harassment","k":"regex","p":"脑子\\s*(?:坏|有病|进水)(?:了|掉|啦|吧)?","w":2.5,"l":"仇恨"},
  {"i":"slur.shaba","c":"slur","t":"harassment","k":"substring","p":"煞笔","w":3.5,"l":"仇恨"},
  {"i":"slur.naocan","c":"slur","t":"harassment","k":"substring","p":"脑残","w":3.5,"l":"仇恨"},
  {"i":"slur.zhizhang","c":"slur","t":"harassment","k":"substring","p":"智障","w":2.5,"l":"仇恨"},
  {"i":"slur.naotan","c":"slur","t":"harassment","k":"substring","p":"脑瘫","w":2.0,"l":"仇恨"},
  {"i":"slur.nt","c":"slur","t":"harassment","k":"word","p":"nt","w":1.8,"l":"仇恨"},
  {"i":"slur.yegou","c":"slur","t":"harassment","k":"substring","p":"野狗","w":2.5,"l":"仇恨"},
  {"i":"slur.fenggou","c":"slur","t":"harassment","k":"substring","p":"疯狗","w":2.5,"l":"仇恨"},
  {"i":"slur.jiangou","c":"slur","t":"harassment","k":"substring","p":"贱狗","w":3.0,"l":"仇恨"},
  {"i":"slur.goudongxi","c":"slur","t":"harassment","k":"substring","p":"狗东西","w":3.0,"l":"仇恨"},
  {"i":"slur.chusheng","c":"slur","t":"harassment","k":"substring","p":"畜生","w":3.0,"l":"仇恨"},
  {"i":"slur.chishi","c":"slur","t":"harassment","k":"regex","p":"(?:去)?吃\\s*屎","w":3.0,"l":"仇恨"},
  {"i":"slur.keyao","c":"slur","t":"harassment","k":"regex","p":"(?:磕|嗑)\\s*药","w":2.5,"l":"仇恨"},
  {"i":"slur.maiyin","c":"slur","t":"harassment","k":"substring","p":"卖淫","w":3.0,"l":"仇恨"},
  {"i":"slur.chou.bare","c":"slur","t":"harassment","k":"substring","p":"丑逼","w":4.0,"l":"仇恨"},
  {"i":"slur.chou.baguai","c":"slur","t":"harassment","k":"substring","p":"丑八怪","w":3.5,"l":"仇恨"},
  {"i":"slur.chou.target","c":"slur","t":"harassment","k":"regex","p":"(?:你|妳|您|他|她|这人|这人长得|长得|看着)(?:真|太|好|又|这么|那么|还挺)?丑","w":2.5,"l":"仇恨"},
  {"i":"en.tranny","c":"slur","t":"harassment","k":"word","p":"tranny","w":5.0,"l":"仇恨"},
  {"i":"en.faggot","c":"slur","t":"harassment","k":"word","p":"faggot","w":5.0,"l":"仇恨"},
  {"i":"en.troon","c":"slur","t":"harassment","k":"word","p":"troon","w":4.5,"l":"仇恨"},
  {"i":"en.shemale","c":"slur","t":"harassment","k":"word","p":"shemale","w":4.5,"l":"仇恨"},
  {"i":"en.groomer","c":"slur","t":"harassment","k":"word","p":"groomer","w":3.5,"l":"仇恨"},
  {"i":"en.biomale","c":"slur","t":"harassment","k":"substring","p":"biological male","w":1.5,"l":"仇恨"},
  {"i":"en.mentallyill","c":"slur","t":"harassment","k":"substring","p":"mentally ill","w":1.5,"l":"仇恨"},
  {"i":"en.41percent","c":"slur","t":"harassment","k":"regex","p":"\\b41\\s?%","w":3.5,"l":"仇恨"},
  {"i":"en.killyourself","c":"threat","t":"harassment","k":"substring","p":"kill yourself","w":6.0,"l":"仇恨"},
  {"i":"en.kys","c":"threat","t":"harassment","k":"word","p":"kys","w":5.0,"l":"仇恨"},
  {"i":"zh.siquanjia","c":"threat","t":"harassment","k":"substring","p":"死全家","w":5.0,"l":"仇恨"},
  {"i":"zh.qusi","c":"threat","t":"harassment","k":"substring","p":"去死","w":4.0,"l":"仇恨"},
  {"i":"zh.nimasile","c":"threat","t":"harassment","k":"substring","p":"你妈死了","w":3.5,"l":"仇恨"},
  {"i":"en.rope","c":"threat","t":"harassment","k":"word","p":"rope","w":1.0,"l":"仇恨"},
  {"i":"zh.huobuguo30","c":"threat","t":"harassment","k":"regex","p":"活不过\\s*(?:30|三十五|35|四十|40)","w":4.5,"l":"仇恨"},
  {"i":"zh.hainengji","c":"threat","t":"harassment","k":"regex","p":"还能活几年","w":3.0,"l":"仇恨"},
  {"i":"zh.bigou","c":"threat","t":"harassment","k":"regex","p":"没.{0,6}狗.{0,4}活[得的]?长","w":4.0,"l":"仇恨"},
  {"i":"zh.lanpigu","c":"slur","t":"harassment","k":"substring","p":"烂屁股","w":3.0,"l":"仇恨"},
  {"i":"zh.piyan","c":"slur","t":"harassment","k":"substring","p":"屁眼","w":2.0,"l":"仇恨"},
  {"i":"spam.tme","c":"spam","t":"harassment","k":"regex","p":"(?:t\\.me|wa\\.me)/","w":3.0,"l":""},
  {"i":"spam.invest","c":"spam","t":"harassment","k":"regex","p":"(?:带单|返利|日入|保本|稳赚|内部渠道)","w":2.0,"l":""},
  {"i":"spam.freegroup","c":"spam","t":"harassment","k":"regex","p":"(?:免费|福利).{0,8}(?:私信|加我|进群)","w":2.5,"l":""},
  {"i":"spam.onlyfans","c":"spam","t":"harassment","k":"substring","p":"onlyfans","w":1.5,"l":""},
  {"i":"nat.wunaoaiguo","c":"nationalism","t":"opinion","k":"substring","p":"无脑爱国","w":3.0,"l":"粉蛆"},
  {"i":"nat.aiguowunao","c":"nationalism","t":"opinion","k":"substring","p":"爱国无脑","w":3.0,"l":"粉蛆"},
  {"i":"nat.gunchu","c":"nationalism","t":"opinion","k":"substring","p":"滚出中国","w":3.0,"l":"粉蛆"},
  {"i":"nat.gunchuguo","c":"nationalism","t":"opinion","k":"substring","p":"滚出国","w":3.0,"l":"粉蛆"},
  {"i":"nat.henguodang","c":"nationalism","t":"opinion","k":"substring","p":"恨国党","w":2.5,"l":"粉蛆"},
  {"i":"nat.duanqiwan","c":"nationalism","t":"opinion","k":"substring","p":"端起碗吃饭","w":2.5,"l":"粉蛆"},
  {"i":"nat.didaozi","c":"nationalism","t":"opinion","k":"substring","p":"递刀子","w":2.0,"l":"粉蛆"},
  {"i":"nat.feichunjihuai","c":"nationalism","t":"opinion","k":"substring","p":"非蠢即坏","w":2.0,"l":"粉蛆"},
  {"i":"nat.guijiu","c":"nationalism","t":"opinion","k":"substring","p":"跪久了","w":2.0,"l":"粉蛆"},
  {"i":"nat.chongyang","c":"nationalism","t":"opinion","k":"substring","p":"崇洋媚外","w":2.0,"l":"粉蛆"},
  {"i":"nat.dashidafei","c":"nationalism","t":"opinion","k":"substring","p":"大是大非","w":1.5,"l":"粉蛆"},
  {"i":"nat.piguwai","c":"nationalism","t":"opinion","k":"substring","p":"屁股歪","w":1.5,"l":"粉蛆"},
  {"i":"nat.jingwai","c":"nationalism","t":"opinion","k":"substring","p":"境外势力","w":1.5,"l":"粉蛆"},
  {"i":"nat.gongzhi","c":"nationalism","t":"opinion","k":"substring","p":"公知","w":2.0,"l":"粉蛆"},
  {"i":"nat.baizuo","c":"nationalism","t":"opinion","k":"substring","p":"白左","w":2.0,"l":"粉蛆"},
  {"i":"nat.lizhongke","c":"nationalism","t":"opinion","k":"substring","p":"理中客","w":2.0,"l":"粉蛆"},
  {"i":"nat.bupanguo","c":"nationalist_slur","t":"harassment","k":"regex","p":"(?:只要)?不(?:叛国|反华|繁华|辱华|卖国|恨国|反共|反中|辱国|反政府)(?:就行|就好|就成|就没事|就可以了|就行了|就够了)","w":3.0,"l":"粉蛆"},
  {"i":"nat.henguo","c":"nationalist_slur","t":"harassment","k":"substring","p":"恨国","w":3.0,"l":"粉蛆"},
  {"i":"nat.fenlie.nation","c":"nationalist_slur","t":"harassment","k":"regex","p":"分裂(?:国家|祖国|中国|国土|势力)","w":3.5,"l":"粉蛆"},
  {"i":"nat.fenlie.bare","c":"nationalist_slur","t":"harassment","k":"substring","p":"分裂","w":2.0,"l":"粉蛆"},
  {"i":"nat.hanjian","c":"nationalist_slur","t":"harassment","k":"substring","p":"汉奸","w":3.5,"l":"粉蛆"},
  {"i":"nat.maiguozei","c":"nationalist_slur","t":"harassment","k":"substring","p":"卖国贼","w":3.5,"l":"粉蛆"},
  {"i":"nat.zhiren","c":"nationalist_slur","t":"harassment","k":"substring","p":"殖人","w":3.5,"l":"粉蛆"},
  {"i":"nat.zhizi","c":"nationalist_slur","t":"harassment","k":"substring","p":"殖子","w":3.0,"l":"粉蛆"},
  {"i":"nat.zhichu","c":"nationalist_slur","t":"harassment","k":"substring","p":"殖蛆","w":4.0,"l":"粉蛆"},
  {"i":"nat.fanzei","c":"nationalist_slur","t":"harassment","k":"substring","p":"反贼","w":3.5,"l":"粉蛆"},
  {"i":"nat.yangnu","c":"nationalist_slur","t":"harassment","k":"substring","p":"洋奴","w":3.0,"l":"粉蛆"},
  {"i":"nat.muyangquan","c":"nationalist_slur","t":"harassment","k":"substring","p":"慕洋犬","w":3.5,"l":"粉蛆"},
  {"i":"nat.xiangjiaoren","c":"nationalist_slur","t":"harassment","k":"substring","p":"香蕉人","w":3.0,"l":"粉蛆"},
  {"i":"nat.jingri","c":"nationalist_slur","t":"harassment","k":"substring","p":"精日","w":3.0,"l":"粉蛆"},
  {"i":"nat.dailudang","c":"nationalist_slur","t":"harassment","k":"substring","p":"带路党","w":3.0,"l":"粉蛆"},
  {"i":"nat.erguizi","c":"nationalist_slur","t":"harassment","k":"substring","p":"二鬼子","w":3.5,"l":"粉蛆"},
  {"i":"nat.shuangbiaogou","c":"nationalist_slur","t":"harassment","k":"substring","p":"双标狗","w":3.0,"l":"粉蛆"},
  {"i":"nat.meifen","c":"nationalist_slur","t":"harassment","k":"substring","p":"美分","w":2.5,"l":"粉蛆"},
  {"i":"nat.guizu","c":"nationalist_slur","t":"harassment","k":"substring","p":"跪族","w":2.0,"l":"粉蛆"},
  {"i":"nat.1450","c":"nationalist_slur","t":"harassment","k":"regex","p":"1450(?!\\s*元)","w":3.0,"l":"粉蛆"},
  {"i":"op.laobaokua","c":"opinion","t":"opinion","k":"substring","p":"劳保跨","w":3.0,"l":"劳保"},
  {"i":"op.fankua","c":"opinion","t":"opinion","k":"substring","p":"反跨","w":2.0,"l":"劳保"},
  {"i":"op.gendercritical","c":"opinion","t":"opinion","k":"substring","p":"gender critical","w":2.0,"l":"劳保"},
  {"i":"op.terf","c":"opinion","t":"opinion","k":"word","p":"terf","w":1.0,"l":"劳保"},
  {"i":"custom.6814d9260de865ce","c":"custom","t":"harassment","k":"substring","p":"性变态","w":6.0,"l":""},
];
const LEX_LABELS = ["顺蛆","劳保","自恨","粉蛆","仇恨"];
const LEX_CATEGORIES = {"transphobia":"反跨侮辱","slur":"侮辱词","threat":"威胁","spam":"引流/垃圾","dogpile":"围攻","nationalism":"极端民族主义","nationalist_slur":"反华扣帽","opinion":"立场用语","custom":"自定义"};
const LEX_WEIGHTS = {"lexicon":1.0,"repeat":1.8,"bot":0.9,"multi_category":1.2,"dogwhistle":2.0,"dogwhistle_aggressive":5.5,"aggression_gate":1.5,"opinion":0.7};
// ==MAGGOT-LEXICON-END==

  // 版本号：改这里之后跑 tools/install_extension.py，会同步到 manifest.json
  const SCRIPT_VERSION = '4.0.0';
  const STORE_KEY = 'fuck_maggot_capture_v3';
  const DEFAULTS = {
    port: 8765,
    token: 'maggot-local',
    auto: true,
    pos: null,
    min: false,
    // 防网暴模式：先全遮住，再并发打分，只自动放出「安全」的
    shield: false,
    shieldMode: 'local', // local | ai | both
  };

  // ———————— 配置（Tampermonkey 存储，失败退回 localStorage）————————
  const hasGM = typeof GM_getValue === 'function';
  const hasGMX = typeof GM_xmlhttpRequest === 'function';

  function cfgGet(key) {
    try {
      if (hasGM) return GM_getValue(key, DEFAULTS[key]);
      const raw = localStorage.getItem(STORE_KEY + '_cfg');
      const obj = raw ? JSON.parse(raw) : {};
      return key in obj ? obj[key] : DEFAULTS[key];
    } catch (e) {
      return DEFAULTS[key];
    }
  }

  function cfgSet(key, value) {
    try {
      if (hasGM) GM_setValue(key, value);
      else {
        const raw = localStorage.getItem(STORE_KEY + '_cfg');
        const obj = raw ? JSON.parse(raw) : {};
        obj[key] = value;
        localStorage.setItem(STORE_KEY + '_cfg', JSON.stringify(obj));
      }
    } catch (e) {
      /* 存不了就算了，本次运行仍然生效 */
    }
  }

  let port = parseInt(cfgGet('port'), 10) || DEFAULTS.port;
  let token = String(cfgGet('token') || DEFAULTS.token);
  let auto = cfgGet('auto') !== false;
  let pos = cfgGet('pos') || null;      // {x, y}：拖过去的位置，下次还在这儿
  let minimized = cfgGet('min') === true;

  // ———————— 与本地软件通信 ————————
  function bridgeOn(p, path, options) {
    const opts = options || {};
    const url = `http://127.0.0.1:${p}${path}`;
    const headers = Object.assign(
      { 'content-type': 'application/json', 'x-maggot-token': token },
      opts.headers || {}
    );

    if (hasGMX) {
      return new Promise((resolve, reject) => {
        GM_xmlhttpRequest({
          method: opts.method || 'GET',
          url,
          headers,
          data: opts.data,
          timeout: 8000,
          onload: (res) => {
            let data = {};
            try {
              data = JSON.parse(res.responseText || '{}');
            } catch (e) {
              /* 非 JSON 就当空 */
            }
            resolve({ status: res.status, data });
          },
          onerror: () => reject(new Error('连不上 127.0.0.1:' + p)),
          ontimeout: () => reject(new Error('超时')),
        });
      });
    }

    return fetch(url, {
      method: opts.method || 'GET',
      headers: { 'content-type': 'application/json', 'x-maggot-token': token },
      body: opts.data,
      signal: AbortSignal.timeout ? AbortSignal.timeout(opts.timeoutMs || 4000) : undefined,
    }).then(async (res) => ({ status: res.status, data: await res.json().catch(() => ({})) }));
  }

  function bridge(path, options) {
    return bridgeOn(port, path, options);
  }

  // Windows 有时候会预留某个端口（bind 报 WinError 10013），软件会按同样的顺序
  // 往后找。这里也按这个顺序探，探到谁就用谁，探到后记下来。
  const PORT_CANDIDATES = [8765, 8766, 8767, 18080, 18888, 28888, 38777, 39321];
  let portVerified = false;
  // 端口 -> 上次失败的时间。冷却期内不再去试（见 discover）
  const portFailedAt = new Map();
  const PORT_COOLDOWN = 15000;

  async function discover() {
    const order = [port].concat(PORT_CANDIDATES.filter((p) => p !== port));
    for (const p of order) {
      // 刚试过失败、又还在冷却期的端口直接跳过 ——
      // 8765 在有些机器上被输入法占着，TCP 能连上但永远不回包，
      // 每个端口都等满超时的话，面板会卡在「探测端口」好几秒。
      const failedAt = portFailedAt.get(p) || 0;
      if (failedAt && Date.now() - failedAt < PORT_COOLDOWN) continue;
      try {
        const res = await bridgeOn(p, '/api/ping', { timeoutMs: 1500 });
        if (res.status === 200 && res.data && res.data.name === 'fuck-maggot') {
          if (p !== port) {
            port = p;
            cfgSet('port', p);
          }
          portFailedAt.delete(p);
          portVerified = true;
          authOk = res.data.auth !== false;
          return true;
        }
        portFailedAt.set(p, Date.now());
      } catch (e) {
        portFailedAt.set(p, Date.now());
        /* 这个端口没人在，试下一个 */
      }
    }
    portVerified = false;
    return false;
  }

  // ———————— 采集状态 ————————
  const seen = new Map(); // id -> item
  const sent = new Set(); // 已上报的 id
  let uploaded = 0;
  let lastOkAt = 0;
  let lastError = '';
  let notice = '';
  let busy = false;
  let authOk = null; // null = 还没探过；false = 连上了但口令不对

  function hash(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i += 1) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return (h >>> 0).toString(16).padStart(8, '0');
  }

  function loadStored() {
    try {
      const raw = localStorage.getItem(STORE_KEY);
      if (!raw) return;
      JSON.parse(raw).forEach((it) => {
        if (it && it.id) seen.set(it.id, it);
      });
    } catch (e) {
      /* 存坏了忽略 */
    }
  }

  function persist() {
    try {
      localStorage.setItem(STORE_KEY, JSON.stringify(Array.from(seen.values()).slice(-2000)));
    } catch (e) {
      /* 配额满了无所谓，内存里还有 */
    }
  }

  // ———————— 平台 ————————
  // 引擎（词表/打分/打码/胶囊）一份，只有「怎么认出一张卡片」分平台。
  const PLATFORM = /(^|\.)bilibili\.com$/.test(location.hostname) ? "bilibili" : "x";

  // 穿透 shadow root 的查询：B 站评论区是 Web Components
  function deepQueryAll(root, selector, depth) {
    if (!root || (depth || 0) > 8) return [];
    const out = [];
    try {
      for (const el of root.querySelectorAll(selector)) out.push(el);
    } catch (e) {
      /* 选择器不支持就算了 */
    }
    for (const el of root.querySelectorAll("*")) {
      if (el.shadowRoot) out.push(...deepQueryAll(el.shadowRoot, selector, (depth || 0) + 1));
    }
    return out;
  }

  function deepQuery(root, selector) {
    return deepQueryAll(root, selector, 0)[0] || null;
  }

  // 取文本时必须自己往下钻 shadow root。
  // 实测（Edge 158）：textContent / innerText **都不会**穿透 shadow ——
  // B 站把评论正文放在 bili-rich-text 的 shadowRoot 里，外层 #content 的
  // textContent 和 innerText 都是空字符串，于是整条卡片「有名字没正文」，
  // 分数算不出来、胶囊也画不出来。所以这里按节点递归，同时走 light DOM
  // 和 shadow DOM 两条路。
  function rawText(el, depth) {
    if (!el || (depth || 0) > 8) return "";
    let out = "";
    for (const node of el.childNodes || []) {
      if (node.nodeType === 3) out += node.nodeValue || "";
      else if (node.nodeType === 1) {
        const tag = node.tagName;
        if (tag === "SCRIPT" || tag === "STYLE" || tag === "TEMPLATE") continue;
        out += rawText(node, (depth || 0) + 1);
      }
    }
    if (el.shadowRoot) {
      for (const node of el.shadowRoot.childNodes || []) {
        if (node.nodeType === 3) out += node.nodeValue || "";
        else if (node.nodeType === 1) {
          const tag = node.tagName;
          if (tag === "SCRIPT" || tag === "STYLE" || tag === "TEMPLATE") continue;
          out += rawText(node, (depth || 0) + 1);
        }
      }
    }
    return out;
  }

  function deepText(el) {
    if (!el) return "";
    let out = rawText(el, 0);
    if (!out.trim()) out = el.innerText || el.textContent || "";
    return out.replace(/\s+/g, " ").trim();
  }

  // —— B 站 ——
  // 真实结构（2024+，站点把评论区做成了一串 Web Components）：
  //   #commentapp > bili-comments(shadow) > #feed > bili-comment-thread-renderer(shadow)
  //     > bili-comment-renderer#comment(shadow) > #header / #content
  //       > bili-rich-text(shadow) > #contents > span  ← 正文真正在这层
  // 正文永远不在 bili-comment-renderer 自己的 light DOM 里，所以取文本、打码、
  // 挂胶囊都必须穿透到最里面那层（见 biliBodyEl）。
  const BILI_CONTENT = "#content, .reply-content, .comment-content";
  const BILI_NAME = "#user-name, .user-name, .sub-user-name, .name";

  function biliCards() {
    // 新 UI 有三层自定义元素，**楼中楼用的是另一个标签**：
    //   bili-comments > shadow > bili-comment-thread-renderer > shadow
    //     > bili-comment-renderer            ← 顶层评论
    //     > div > bili-comment-replies-renderer > div > div
    //         > bili-comment-reply-renderer  ← 楼中楼回复
    // 只收 bili-comment-renderer 的话，楼中楼一条都进不来（用户反馈的正是这个）。
    const modern = deepQueryAll(document.body, "bili-comment-renderer, bili-comment-reply-renderer");
    if (modern.length) return modern;
    // 老 UI：.reply-item / .sub-reply-item
    return Array.from(document.querySelectorAll(".reply-item, .sub-reply-item"));
  }

  // 正文容器 = 真正装着文字节点的那个元素
  // （bili-rich-text 的 #contents；老 UI 就是 #content / .reply-content 本身）
  function biliBodyEl(card) {
    if (!card) return null;
    const root = card.shadowRoot || card;
    const rich = deepQuery(root, "bili-rich-text");
    if (rich) {
      const inner = (rich.shadowRoot && deepQuery(rich.shadowRoot, "#contents")) || null;
      return inner || rich;
    }
    return deepQuery(root, BILI_CONTENT) || deepQuery(root, "#contents") || null;
  }

  // 胶囊和「显示原文」挂在正文块外面（#content 这一层），不能塞进 shadow 深处
  function biliContentView(card) {
    if (!card) return null;
    const root = card.shadowRoot || card;
    const direct = deepQuery(root, BILI_CONTENT);
    if (direct) return direct;
    // 楼中楼（bili-comment-reply-renderer）的模板里，正文外层不一定叫 #content：
    // 结构是  div > div[1] > bili-rich-text > shadow > p > span 。
    // 那就退一步，用「包住 bili-rich-text 的那个元素」当锚点 —— 位置一样，
    // 胶囊照样插在正文正上方，不会跑到句子中间去。
    const rich = deepQuery(root, "bili-rich-text");
    if (rich && rich.parentElement) return rich.parentElement;
    return null;
  }

  // 页脚那种「2026-11-29 21:01 2 回复 复制评论链接 加入黑名单 举报」既不是正文，
  // 也不该被当成正文送去打分。宁可这条不收，也不能把页脚当人说的话记进库。
  const BILI_FOOTER_RE = /(复制评论链接|加入黑名单|举报)/;

  function biliText(card) {
    const body = biliBodyEl(card);
    const text = deepText(body);
    if (text) return text;
    // 正文块都找不到（纯图片评论、已删除、折叠占位…）：
    // 以前这里兜底成「整卡文本去掉昵称」，结果把时间/回复/举报那一行当成了评论内容。
    const root = card.shadowRoot || card;
    const whole = deepText(root);
    if (!whole) return "";
    if (BILI_FOOTER_RE.test(whole)) return "";
    // 去掉昵称后还有实际内容才认
    const name = biliNameEl(card);
    let rest = whole;
    if (name) {
      const n = deepText(name);
      if (n) rest = rest.split(n).join(" ");
    }
    rest = rest.replace(/\s+/g, " ").trim();
    // 只剩时间/回复/点赞这些按钮字样的也不收
    if (!rest || /^(?:[\d\-: ]*)?(?:回复|点赞|分享|举报|复制评论链接|加入黑名单|\d+)*$/.test(rest)) {
      return "";
    }
    return rest;
  }

  function biliNameEl(card) {
    const root = card.shadowRoot || card;
    const direct = deepQuery(root, BILI_NAME);
    if (direct && deepText(direct)) return direct;
    // 兜底：space.bilibili.com 链接里文字非空的那个
    for (const a of deepQueryAll(root, 'a[href*="space.bilibili.com"]')) {
      if (deepText(a)) return a;
    }
    return direct;
  }

  function biliAuthor(card) {
    // 组件数据里有权威的 nickname + mid，比从 DOM 里抠文字稳
    // （隔离世界读不到 __data，靠 main.js 抄好的 data-maggot-* 属性）
    const sMid = biliAttr(card, "mid");
    const sName = biliAttr(card, "uname");
    if (sMid || sName) {
      return { id: sMid, screen_name: sMid || sName, name: sName || sMid };
    }
    const member = (card.__data && card.__data.member) || null;
    const el = biliNameEl(card);
    const domName = deepText(el);
    if (member) {
      const name = String(member.uname || "").trim();
      const mid = String(member.mid || "").trim();
      if (name || mid) {
        return { id: mid, screen_name: mid || name, name: name || mid };
      }
    }
    // uid：优先从链接里拿（space.bilibili.com/<uid>）
    const root = card.shadowRoot || card;
    for (const a of deepQueryAll(root, 'a[href*="space.bilibili.com"]')) {
      const m = (a.getAttribute("href") || "").match(/space\.bilibili\.com\/(\d+)/);
      if (m) return { id: m[1], screen_name: m[1], name: domName || m[1] };
    }
    return { id: "", screen_name: domName || "", name: domName || "" };
  }

  // 用户头像只认 /bfs/face/。B 站同一个评论区里还塞着别的 <img>：
  //   等级图标  //i0.hdslb.com/bfs/seed/jinkela/.../level_6.svg
  //   大会员    //i0.hdslb.com/bfs/vip/...
  //   动态配图  //i2.hdslb.com/bfs/new_dyn/...
  // 以前兜底写的是 `img`（任何 img），于是一堆账号的头像被存成了等级图标。
  const BILI_FACE_RE = /\/bfs\/face\/|\/bfs\/user_face\/|noface|no_face|default_face/i;

  function looksLikeFace(src) {
    return !!src && BILI_FACE_RE.test(src);
  }

  // srcset 里可能有多个候选（"a.jpg 1x, b.jpg 2x"），全拆出来
  function srcsetUrls(value) {
    if (!value) return [];
    return String(value)
      .split(",")
      .map((part) => (part || "").trim().split(/\s+/)[0] || "")
      .filter(Boolean);
  }

  function tidyFace(src) {
    if (!src) return "";
    let s = String(src).trim();
    if (s.startsWith("//")) s = "https:" + s;
    if (!looksLikeFace(s)) return "";
    // @96w_96h_1c_1s.webp -> @160w_160h_1c（要个清楚点的）
    return s.replace(/@[^/]*$/, "@160w_160h_1c");
  }

  // 把一个元素（含它的影子树，一层）序列化成 HTML：
  // 头像有时是通过 <template> / 组件内部模板写进去的，DOM 上抓不到 <img>，
  // 但字符串里一定有那个 /bfs/face/ 地址。
  function htmlWithShadows(el) {
    if (!el) return "";
    let html = el.innerHTML || "";
    try {
      for (const kid of el.querySelectorAll("*")) {
        if (kid.shadowRoot) html += " " + kid.shadowRoot.innerHTML;
      }
    } catch (e) {
      /* 跨不过去就算了 */
    }
    return html;
  }

  function biliAvatar(card) {
    const root = card.shadowRoot || card;
    // 0. 最快也最准：main.js 从组件的 __data.member.avatar 抄过来的属性
    const stamped = tidyFace(biliAttr(card, "avatar"));
    if (stamped) return stamped;
    // 0b. 主世界注入时能直接读组件数据
    const member = (card.__data && card.__data.member) || null;
    if (member) {
      const direct = tidyFace(member.avatar);
      if (direct) return direct;
      const item = member.avatar_item || {};
      for (const key of ["url", "src", "uri"]) {
        const url = tidyFace(item[key]);
        if (url) return url;
      }
    }
    const cands = [];
    // 1. 明确的头像组件
    const avatars = deepQueryAll(
      root,
      "bili-avatar, .bili-avatar, #user-avatar, .sub-user-avatar, [class*=avatar]"
    );
    for (const el of avatars) {
      for (const img of deepQueryAll(el, "img")) {
        cands.push(img.getAttribute("src"));
        cands.push(img.getAttribute("data-src"));
        cands.push(...srcsetUrls(img.getAttribute("srcset")));
        cands.push(...srcsetUrls(img.getAttribute("data-srcset")));
      }
      for (const src of deepQueryAll(el, "source")) {
        cands.push(...srcsetUrls(src.getAttribute("srcset")));
      }
      let bg = el.getAttribute("style") || "";
      try {
        bg += " " + (window.getComputedStyle(el).backgroundImage || "");
      } catch (e) {
        /* 拿不到就算了 */
      }
      const m = bg.match(/url\(["']?(.+?)["']?\)/);
      if (m) cands.push(m[1]);
    }
    // 2. 卡片里所有 img / source，但只认 /bfs/face/
    for (const img of deepQueryAll(root, "img")) {
      cands.push(img.getAttribute("src"));
      cands.push(img.getAttribute("data-src"));
      cands.push(...srcsetUrls(img.getAttribute("srcset")));
      cands.push(...srcsetUrls(img.getAttribute("data-srcset")));
    }
    for (const src of deepQueryAll(root, "source")) {
      cands.push(...srcsetUrls(src.getAttribute("srcset")));
    }
    for (const raw of cands) {
      const url = tidyFace(raw);
      if (url) return url;
    }
    // 3. 兜底：整张卡片的 HTML（含影子树）里找第一个 /bfs/face/ 地址。
    //    这一步能盖住「头像压根不在 <img> 里」的所有版本差异。
    const html = htmlWithShadows(root);
    const m = html.match(/\/\/[a-z0-9.-]*hdslb\.com\/bfs\/(?:face|user_face)\/[^"'\s\\<>]+/i);
    if (m) return tidyFace(m[0]);
    // 实在认不出来就空着（界面会显示占位符）—— 总比把等级图标当头像强
    return "";
  }

  function biliTime(card) {
    const root = card.shadowRoot || card;
    const el = deepQuery(root, "#pubdate, .pb-time, .sub-time, time");
    const raw = el ? el.getAttribute("datetime") || deepText(el) : "";
    if (!raw) return "";
    const parsed = new Date(raw);
    return isNaN(parsed.getTime()) ? raw : parsed.toISOString();
  }

  // —— rpid 索引 ——
  // 卡片自己的 __data 有时「晚一拍」才有（组件先建元素、后灌数据），
  // 也可能某些模板干脆不把 __data 挂到元素上。但**父楼**的 __data.replies[]
  // 里通常已经有整串回复（含 rpid）。所以再建一张「正文 -> rpid」的表兜底。
  let rpidMap = null;
  let rpidMapAt = 0;

  function normKey(text) {
    return String(text || "").replace(/\s+/g, "").slice(0, 160);
  }

  function biliRpidMap() {
    const now = Date.now();
    if (rpidMap && now - rpidMapAt < 1500) return rpidMap;
    const map = new Map();
    const add = (obj) => {
      if (!obj) return;
      const rpid = obj.rpid_str || obj.rpid;
      const text = obj.content && obj.content.message;
      if (rpid && text && /^\d{3,}$/.test(String(rpid))) {
        map.set(normKey(text), String(rpid));
      }
    };
    for (const card of deepQueryAll(
      document.body,
      "bili-comment-renderer, bili-comment-reply-renderer"
    )) {
      const d = card.__data;
      if (!d) continue;
      add(d);
      if (Array.isArray(d.replies)) d.replies.forEach(add);
    }
    rpidMap = map;
    rpidMapAt = now;
    return map;
  }

  function biliIdFrom(text) {
    const key = normKey(text);
    if (!key) return "";
    const map = biliRpidMap();
    if (map.has(key)) return map.get(key);
    // 正文被截断/加了「回复 @某人 :」前缀时，用包含关系再试一次
    for (const [k, v] of map) {
      if (k.length >= 8 && (k.includes(key) || key.includes(k))) return v;
    }
    return "";
  }

  // 返回空字符串 = 「这条还没有 rpid」。调用方要**跳过**它，等下一轮再收，
  // 绝不能用正文哈希顶上（那样链接永远定位不到评论，也没法删）。
  //
  // ★ 首选 data-maggot-* 属性：扩展跑在**隔离世界**，读不到页面挂在元素上的
  //   `__data`（expando 属性不跨世界共享）。由 main.js（world: "MAIN"）
  //   把 rpid / oid / 昵称 / 头像抄成属性，两边都能读。
  function biliAttr(card, name) {
    return (card && card.getAttribute && card.getAttribute("data-maggot-" + name)) || "";
  }

  function biliId(card) {
    const stamped = biliAttr(card, "rpid");
    if (stamped && /^\d{3,}$/.test(stamped)) return stamped;
    // 主世界直接注入（调试/测试）时 __data 是能读到的
    const data = card.__data || null;
    if (data) {
      const r = data.rpid_str || data.rpid;
      if (r && /^\d{3,}$/.test(String(r))) return String(r);
    }
    const own =
      card.getAttribute("data-id") ||
      card.getAttribute("data-rpid") ||
      (card.id || "").replace(/\D+/g, "");
    if (own) return String(own);
    const root = card.shadowRoot || card;
    // 楼层号有时挂在卡片内部（影子树里）而不是卡片元素上
    for (const el of deepQueryAll(root, "[data-id], [data-rpid]")) {
      const v = el.getAttribute("data-id") || el.getAttribute("data-rpid") || "";
      if (/^\d{3,}$/.test(v)) return v;
    }
    const a = deepQuery(root, 'a[href*="#reply"], a[href*="reply"]');
    if (a) {
      const m = (a.getAttribute("href") || "").match(/#reply(\d+)/);
      if (m) return m[1];
    }
    // 最后：拿正文去索引里换 rpid（父楼的 replies 数组里通常有）
    const byText = biliIdFrom(textOf(card));
    if (byText) return byText;
    return "";
  }

  // 这条评论的「原始数据」——删评论要用 oid / type / rpid / 作者 mid
  // 组件数据不一定在卡片上（见 biliId 的说明），所以每一项都要有兜底。
  function biliOid(card) {
    const stamped = biliAttr(card, "oid");
    if (stamped) return stamped;
    const d = (card && card.__data) || null;
    if (d && (d.oid_str || d.oid)) return String(d.oid_str || d.oid);
    if (card && card.__oid) return String(card.__oid);
    // bili-comments 上的 data-params="1,117705021595025"：第二个就是稿件 oid
    const host = deepQuery(document.body, "bili-comments");
    const p = host && host.getAttribute("data-params");
    if (p) {
      const parts = String(p).split(",");
      if (parts.length > 1 && /^\d+$/.test(parts[1].trim())) return parts[1].trim();
    }
    return "";
  }

  function biliData(card) {
    const d = (card && card.__data) || null;
    const rpid = biliAttr(card, "rpid") || (d && (d.rpid_str || d.rpid)) || biliId(card);
    const oid = biliOid(card);
    if (!rpid || !oid) return null;
    return {
      rpid: String(rpid),
      oid: String(oid),
      type: String(biliAttr(card, "type") || (d && d.type) || card.__type || "1"),
      mid: String(biliAttr(card, "mid") || (d && ((d.member && d.member.mid) || d.mid)) || ""),
    };
  }

  // ———————— 从 DOM 抽取 ————————
  // —— 「一条推文」的边界 ——
  // 不能只认 <article>：X 换过容器（现在是 div[data-testid=cellInnerDiv]，
  // 也有 [role=article] 的写法）。一旦容器变了，按 article 扫就是 0 命中 ——
  // 表现是「扫到 N 条卡片但没有画出任何胶囊」，而且那 N 条里连正文都没有。
  // 所以：以「正文」为锚点找卡片，再把这些容器都当候选。
  const UNIT_SEL =
    'article,[role="article"],[data-testid="cellInnerDiv"],[data-maggot-unit="1"]';
  const CARD_SEL = 'article,[role="article"],[data-testid="cellInnerDiv"]';

  // 正文节点：不再只认 testid —— X 换过一次（现在有的页面根本没有
  // [data-testid="tweetText"]）。正文一定带 lang + dir="auto"，这是稳的。
  const TEXT_SEL = '[data-testid="tweetText"], [data-testid="tweetTextContainer"], div[dir="auto"][lang]';

  function unitOf(el) {
    return el ? el.closest(UNIT_SEL) : null;
  }

  // 页面上的候选卡片：所有正文节点所属的容器 + 所有 article
  // ★ 只保留**最内层**：X 常常是 cellInnerDiv > div[role=article] > 正文，
  // 两层都当卡片的话，同一段正文会被装饰两次、而且彼此的「已经画过」检查
  // 互相看不见 —— 表现就是同一个位置每隔几秒多一个胶囊，越堆越多。
  function collectUnits() {
    if (PLATFORM === "bilibili") return biliCards();
    const all = [];
    const add = (el) => {
      if (el && unitOf(el) === el && !all.includes(el)) all.push(el);
    };
    for (const text of document.querySelectorAll(TEXT_SEL)) {
      add(unitOf(text));
    }
    for (const card of document.querySelectorAll(CARD_SEL)) add(card);
    // 只去掉「自己没有正文、纯属外壳」的容器（比如 cellInnerDiv 套着
    // div[role=article]）。注意不能只看包含关系：一条转帖卡片的 <article> 里
    // 还套着引用块，那个也必须保留，否则转帖本身就没有胶囊了。
    return all.filter(
      (unit) =>
        ownQueryAll(unit, TEXT_SEL).length > 0 ||
        !all.some((other) => other !== unit && unit.contains(other))
    );
  }

  // 把引用块标成单元（幂等，每次扫描先跑一遍）
  //
  // ★ 这一步最容易出事：X 的卡片里本来就有一堆 div[role=link]
  // （整条卡片可点、图片可点、引用块可点）。一旦把「包住整条推文」的那个
  // 标成单元，这条卡片自己的正文就会被 ownQuery 排除掉 —— 表现就是**完全没有胶囊**。
  // 所以：只认「不包含本条作者名」的块，标完再自检一次，破坏就撤销。
  function markUnits() {
    for (const article of document.querySelectorAll(CARD_SEL)) {
      // 用未过滤的第一个 User-Name：它一定是本条作者自己的
      const firstBoxName = article.querySelector('[data-testid="User-Name"]');
      const markedHere = [];
      for (const box of article.querySelectorAll('div[role="link"]')) {
        if (box.dataset.maggotUnit === '1') continue;
        if (box.closest('article') !== article) continue;
        if (box.querySelector('article')) continue; // 真嵌套的交给它自己
        if (firstBoxName && box.contains(firstBoxName)) continue; // 包住整条卡片 → 不是引用
        if (!box.querySelector(TEXT_SEL)) continue;
        if (!box.querySelector('[data-testid="User-Name"]')) continue;
        box.dataset.maggotUnit = '1';
        markedHere.push(box);
      }
      // 自检：标完之后本条卡片的正文应该还在。找不到就全撤掉。
      if (markedHere.length) {
        const ownText = ownQueryAll(article, TEXT_SEL);
        const anyText = article.querySelectorAll(TEXT_SEL).length;
        if (!ownText.length && anyText > 0) {
          for (const box of markedHere) delete box.dataset.maggotUnit;
        }
      }
    }
  }

  // —— 取「属于这条推文自己」的节点 ——
  // 直接 querySelector 会先命中引用块里的节点，于是标签被贴到引用的那条上。
  // 这里把「最近的单元祖先不是自己」的节点全部跳过。
  function ownQuery(root, selector) {
    if (!root) return null;
    const all = root.querySelectorAll(selector);
    for (const el of all) {
      if (unitOf(el) === root) return el;
    }
    return null;
  }

  function ownQueryAll(root, selector) {
    if (!root) return [];
    return Array.from(root.querySelectorAll(selector)).filter((el) => unitOf(el) === root);
  }

  function textOf(node) {
    if (PLATFORM === "bilibili") return biliText(node);
    const texts = ownQueryAll(node, TEXT_SEL);
    if (texts.length) return texts[0].innerText || texts[0].textContent || '';
    // 兜底：万一单元划分出岔子，整条卡片只有一段正文时就用它
    // （只有一段就不可能串位，宁可上标签也别整条没标记）
    const all = node.querySelectorAll(TEXT_SEL);
    if (all.length === 1) return all[0].innerText || all[0].textContent || '';
    return '';
  }

  // 头像：X 的头像都是 pbs.twimg.com/profile_images/...，把 _normal 换成 400x400 更清楚
  function avatarOf(node) {
    if (PLATFORM === "bilibili") return biliAvatar(node);
    const img = ownQuery(node, 'img[src*="profile_images"]');
    if (!img) return '';
    const src = img.getAttribute('src') || '';
    return src.replace(/_(normal|bigger|mini|200x200)(\.\w+)$/, '_400x400$2');
  }

  function authorOf(node) {
    if (PLATFORM === "bilibili") return biliAuthor(node);
    const nameBox = ownQuery(node, '[data-testid="User-Name"]');
    const scope = nameBox || node;
    for (const a of scope.querySelectorAll('a[href^="/"]')) {
      const href = a.getAttribute('href') || '';
      const m = href.match(/^\/([A-Za-z0-9_]{1,15})(?:\/|$)/);
      if (
        m &&
        !['home', 'explore', 'notifications', 'messages', 'i', 'search', 'settings', 'compose'].includes(m[1])
      ) {
        const display = nameBox ? (nameBox.innerText || '').split('\n')[0].trim() : '';
        return { screen_name: m[1], name: display };
      }
    }
    return { screen_name: '', name: '' };
  }

  function ownTime(node) {
    return ownQuery(node, 'time[datetime]');
  }

  function statusOf(node) {
    if (PLATFORM === "bilibili") {
      const id = biliId(node);
      // 链接只保留 源 + 路径：B 站会往地址栏塞 spm_id_from / vd_source / t 这些
      // 跟踪参数，带进库里又长又没用。换成 #reply<rpid> 就能直接定位到那条评论：
      //   https://www.bilibili.com/video/BV1v9ykzGEx2/#reply321942584897
      const base = location.origin + location.pathname;
      // ★ 拿不到 rpid 时**不再**用正文哈希顶上：哈希主键的条目点开只能到视频页、
      //   定位不到评论，也删不掉，纯属垃圾数据。返回空 id，调用方跳过，
      //   等组件的 __data 到位后下一轮扫描会正常收进来。
      return {
        id: id || "",
        url: id ? base + "#reply" + id : "",
        handle: "",
      };
    }
    // 优先用「时间戳那个链接」——它永远指向这条推文自己。
    // 用 querySelector 找第一个 /status/ 链接，在引用推文/回复卡片上会指到别人。
    const time = ownTime(node);
    let link = time && time.closest('a') ? time.closest('a') : null;
    if (!link) link = ownQuery(node, 'a[href*="/status/"]');
    if (!link) link = ownQueryAll(node, 'a[href*="/status/"]')[0] || null;
    if (!link) return { id: '', url: '', handle: '' };
    const href = link.getAttribute('href') || '';
    const m = href.match(/\/([A-Za-z0-9_]{1,15})\/status\/(\d+)/);
    if (!m) return { id: '', url: '', handle: '' };
    // 链接里的 handle 就是**这条推文的作者**，比 DOM 里猜的可靠得多
    return { id: m[2], url: `https://x.com/${m[1]}/status/${m[2]}`, handle: m[1] };
  }

  function timeOf(node) {
    if (PLATFORM === "bilibili") return biliTime(node);
    const t = ownTime(node);
    return t ? t.getAttribute('datetime') || '' : '';
  }

  // 卡片上方那行灰字：「xxx 回复了你」「xxx 赞了你的帖子」…
  function contextOf(node) {
    const el = ownQuery(node, '[data-testid="socialContext"]');
    return el ? el.innerText || el.textContent || '' : '';
  }

  // 「Replying to @a @b」——判断这条是不是回你的帖子
  function replyToOf(article, exclude) {
    // 用 textContent 而不是 innerText：innerText 会强制排版，几十张卡就是几十次 layout
    const text = article.textContent || '';
    if (!/(Replying to|回复)/.test(text)) return '';
    const handles = [];
    for (const a of article.querySelectorAll('a[href^="/"]')) {
      const m = (a.getAttribute('href') || '').match(/^\/([A-Za-z0-9_]{1,15})$/);
      if (!m) continue;
      const name = m[1];
      if (['home', 'explore', 'notifications', 'messages', 'i', 'search', 'settings'].includes(name)) continue;
      if (exclude && name.toLowerCase() === String(exclude).toLowerCase()) continue; // 作者自己不算
      if (!handles.includes(name)) handles.push(name);
    }
    return handles.join(',');
  }

  // 我自己的 handle —— 界面上判断「回复的是不是你的帖子」要用
  let myHandleCache = '';
  // 我自己的头像 / 昵称 / handle —— 界面上右上角要显示
  function myProfile() {
    const box = document.querySelector('[data-testid="SideNav_AccountSwitcher_Button"]');
    if (!box) return null;
    const img = box.querySelector("img");
    const text = (box.innerText || "").replace(/\s+/g, " ").trim();
    const handle = text.match(/@([A-Za-z0-9_]{1,15})/);
    const name = text.replace(/@[A-Za-z0-9_]{1,15}/, "").trim();
    const src = img ? img.getAttribute("src") || "" : "";
    return {
      name: name.slice(0, 80),
      screen_name: handle ? handle[1] : "",
      avatar: src.replace(/_(normal|bigger|mini|200x200)(\.\w+)$/, "_400x400$2"),
    };
  }

  function myHandle() {
    if (myHandleCache) return myHandleCache;
    const switcher = document.querySelector('[data-testid="SideNav_AccountSwitcher_Button"]');
    if (switcher) {
      const m = (switcher.innerText || '').match(/@([A-Za-z0-9_]{1,15})/);
      if (m) {
        myHandleCache = m[1];
        return myHandleCache;
      }
    }
    const profile = document.querySelector('a[data-testid="AppTabBar_Profile_Link"]');
    if (profile) {
      const m = (profile.getAttribute('href') || '').match(/^\/([A-Za-z0-9_]{1,15})$/);
      if (m) {
        myHandleCache = m[1];
        return myHandleCache;
      }
    }
    return '';
  }

  // 通知流里「赞了 / 转推了 / 关注了」不是回复。收进来会把**你的原帖正文**
  // 当成对方说的话，等于凭空造一条假回复。
  const NOT_A_REPLY = /(liked|reposted|followed|赞过|赞了|喜欢了|转推了|关注了你)/i;

  // 广告 / 推广：X 会在卡片上放一个 Promoted / 广告 / 推广 标记
  const AD_RE = /^(promoted|sponsored|ad|广告|推广|赞助|推广内容|速推)$/i;

  function isAd(node) {
    const ctx = (contextOf(node) || "").trim();
    if (ctx && AD_RE.test(ctx)) return true;
    for (const s of node.querySelectorAll("span")) {
      const t = (s.textContent || "").trim();
      if (t && t.length <= 10 && AD_RE.test(t)) return true;
    }
    return false;
  }

  function extract(article, me, status) {
    const author = authorOf(article);
    // 拿不到推文 ID 的卡片一律不收：这种卡里没有 /status/ 链接，
    // 作者只能靠 DOM 猜，猜错就是"把别人的话记成别人说的"甚至张冠李戴。
    if (!status.id) return null;
    // 作者以推文链接里的 handle 为准（X 自己生成的，不会错），
    // DOM 里那个 User-Name 在通知卡片上可能指到别人
    const handle = status.handle || author.screen_name || author.name || "";
    if (me && handle && handle.toLowerCase() === me) {
      return null; // 自己的发言不收（服务端还会再挡一次）
    }
    if (NOT_A_REPLY.test(contextOf(article) || '')) return null;
    if (isAd(article)) return null;
    const text = textOf(article).trim();
    if (!text) return null; // 没正文的（纯图片回复）不收，免得把父帖正文张冠李戴
    // B站 没有 @handle，昵称也认不出来时也不该整条丢掉（用正文哈希兜底去重）
    if (!handle && PLATFORM !== "bilibili") return null;
    return {
      id: status.id,
      platform: PLATFORM,
      // 哪一版扩展采的：软件会把整条存进 raw，排查「是不是没重载」时有据可查
      script_version: SCRIPT_VERSION,
      kind: location.pathname.startsWith('/notifications') ? 'mention' : 'reply',
      author: { screen_name: handle, name: author.name, avatar: avatarOf(article) },
      text,
      created_at: timeOf(article),
      url: status.url,
      reply_to: replyToOf(article, handle),
      captured_from: location.href,
      captured_at: new Date().toISOString(),
    };
  }

  function scanOnce() {
    // 一次扫描只解析一次自己的 handle（每张卡都查会拖慢整轮，慢到抓不住）
    const me = (myHandle() || '').toLowerCase();
    try {
      markUnits();
    } catch (e) {
      console.warn('[maggot] 标记引用块失败，跳过本轮标记：', e);
    }
    // 卡片 = 正文所属容器（article / role=article / cellInnerDiv）+ 被标出来的引用块
    const nodes = collectUnits();
    let added = 0;
    for (const node of nodes) {
      // B 站的卡片是自定义元素（不在 UNIT_SEL 里），不能套这个「顶层单元」判断
      if (PLATFORM !== "bilibili" && unitOf(node) !== node) continue;
      try {
        // 先用便宜的方式（只看链接）判断是不是已经收过，
        // 命中就跳过，不再读 innerText（那是整轮里最贵的一步）
        const status = statusOf(node);
        if (status.id && seen.has(status.id)) {
          // 收过了也要补一次装饰：X 滚动时节点会被复用，标签会被冲掉
          if (scoreCache.has(status.id)) decorate(node, scoreCache.get(status.id));
          else queueScore(node, status.id, textOf(node).trim());
          continue;
        }
        const item = extract(node, me, status);
        if (!item) {
          // B 站：拿不到 rpid 就整条跳过（不采集、也不画胶囊）。
          // 用正文哈希兜底的话，条目点开定位不到评论、也删不掉，是纯垃圾数据；
          // 组件的 __data 到位后下一轮扫描会正常收进来。
          if (PLATFORM === "bilibili") continue;
          // 收不进来（比如帖子详情页的主楼没有自己的 status 链接，
          // 只有引用块里那个）也要能上标签 —— 用正文哈希当 key。
          const ownText = textOf(node).trim();
          if (ownText) {
            const key = 'h' + hash(ownText.slice(0, 160));
            if (scoreCache.has(key)) decorate(node, scoreCache.get(key));
            else queueScore(node, key, ownText);
          }
          continue;
        }
        if (seen.has(item.id)) {
          if (!scoreCache.has(item.id)) scoreCache.set(item.id, scoreText(item.text));
          decorate(node, scoreCache.get(item.id));
          continue;
        }
        seen.set(item.id, item);
        queueScore(node, item.id, item.text);
        added += 1;
      } catch (e) {
        // 单张卡片出错不要拖垮整轮（X 的 DOM 千奇百怪）
        console.warn('[maggot] 这条卡片处理失败，跳过：', e);
      }
    }
    if (added) persist();
    return added;
  }

  function unsent() {
    const out = [];
    for (const [id, it] of seen) if (!sent.has(id)) out.push(it);
    return out;
  }

  // ———————— 把登录状态同步给本机软件 ————————
  // auth_token 是 HttpOnly，页面 JS 读不到；但油猴有 GM_cookie（扩展的 cookies 权限），
  // 能读到。这样就不用你手动去 F12 里复制了。
  async function gmCookieList(name) {
    const api =
      (typeof GM_cookie !== "undefined" && GM_cookie) ||
      (typeof GM !== "undefined" && GM.cookie) ||
      null;
    if (!api || typeof api.list !== "function") return null;
    const details = { url: "https://x.com/", name };
    try {
      if (api.list.length >= 2) {
        // 旧版：GM_cookie.list(details, callback)
        return await new Promise((resolve) => {
          try {
            api.list(details, (items) => resolve(items || []));
          } catch (e) {
            resolve(null);
          }
        });
      }
      // 新版：GM.cookie.list(details) 返回 Promise
      return await api.list(details);
    } catch (e) {
      return null;
    }
  }

  let loginPushed = false;

  // —— 读自己的登录 cookie ——
  // 扩展里由后台 service worker 用 chrome.cookies 读（有 cookies 权限，能读 HttpOnly）；
  // 没有扩展上下文就退回 GM_cookie（留着兼容）。
  async function readCookieJar() {
    try {
      if (
        typeof chrome !== "undefined" &&
        chrome.runtime &&
        typeof chrome.runtime.sendMessage === "function"
      ) {
        const res = await chrome.runtime.sendMessage({
          type: "maggot-cookies",
          url: PLATFORM === "bilibili" ? "https://www.bilibili.com/" : "https://x.com/",
        });
        if (res && res.jar && res.jar.auth_token) return res.jar;
      }
    } catch (e) {
      /* 不在扩展上下文里 */
    }
    const jar = {};
    for (const name of ["auth_token", "ct0", "twid"]) {
      const items = await gmCookieList(name);
      if (items && items.length && items[0] && items[0].value) {
        jar[name] = items[0].value;
      }
    }
    return jar;
  }

  async function pushLogin(silent) {
    const jar = await readCookieJar();
    if (!jar.auth_token || !jar.ct0) {
      if (!silent) {
        setNotice("读不到登录 cookie —— 请在软件里手动填一次", 7000);
      }
      return false;
    }
    const text = Object.keys(jar)
      .map((k) => `${k}=${jar[k]}`)
      .join("; ");
    try {
      const res = await bridge("/api/setup", {
        method: "POST",
        data: JSON.stringify({ cookies: text, handle: myHandle() }),
      });
      if (res.status === 200 && res.data && res.data.ok) {
        setNotice("已把登录状态同步给软件", 5000);
        return true;
      }
      if (!silent) {
        setNotice("同步失败：" + ((res.data && res.data.message) || res.status), 7000);
      }
    } catch (e) {
      if (!silent) setNotice("同步失败：" + (e.message || e), 7000);
    }
    return false;
  }

  // ———————— 就地打分：分数和标签直接画在推文上 ————————
  const scoreCache = new Map(); // key -> {score, labels, suggested, level, masked, locked}
  const pendingScore = new Map(); // key -> {text}
  const articleByKey = new Map(); // key -> <article>
  let scoreTimer = null;
  let badged = 0;

  // 颜色照抄软件界面（gui.py 里的 .badge / .lbl-*），一眼能对上
  const BADGE_STYLE = `
    .maggot-badge{display:inline-flex;align-items:center;gap:4px;margin-left:8px;
      font:600 11px/1.55 system-ui,"Segoe UI",sans-serif;vertical-align:middle;white-space:nowrap}
    .maggot-badge .m-score{color:#e6e8eb;font-weight:700;font-variant-numeric:tabular-nums}
    .maggot-badge .m-chip{padding:0 7px;border-radius:999px;font-weight:500}
    .maggot-badge .m-block{background:rgba(229,72,77,.16);color:#ff8f92}
    .maggot-badge .m-review{background:rgba(245,165,36,.16);color:#ffc466}
    .maggot-badge .m-safe{background:rgba(59,165,93,.16);color:#7ee2a1}
    .maggot-badge .m-locked{background:rgba(255,212,121,.16);color:#ffd479}
    .maggot-badge .m-shun{background:rgba(255,140,90,.10);color:#ff9d6e}
    .maggot-badge .m-laobao{background:rgba(59,130,246,.10);color:#93c0ff}
    .maggot-badge .m-zihen{background:rgba(160,110,240,.10);color:#c9a6ff}
    .maggot-badge .m-fen{background:rgba(245,165,36,.10);color:#ffc466}
    .maggot-badge .m-chou{background:rgba(229,72,77,.10);color:#ff9ea1}
    .maggot-badge .m-del,.maggot-badge .m-ai,.maggot-badge .m-reply,
    .maggot-badge .m-airesult{cursor:pointer;padding:0 6px;border-radius:999px;font-weight:600}
    .maggot-badge .m-del{border:1px solid rgba(229,72,77,.55);color:#ff8f92;background:rgba(229,72,77,.08)}
    .maggot-badge .m-ai{border:1px solid rgba(160,110,240,.5);color:#c9a6ff;background:rgba(160,110,240,.10)}
    .maggot-badge .m-reply{border:1px solid rgba(59,130,246,.5);color:#93c0ff;background:rgba(59,130,246,.10)}
    .maggot-badge .m-airesult{background:rgba(160,110,240,.16);color:#d7c2ff;cursor:default}
    /* 回复弹层：位置由 JS 算（靠近点击处、不压住评论），标题栏可拖动 */
    .m-composer{position:fixed;z-index:2147483000;width:380px;max-width:calc(100vw - 16px);
      background:#161a20;color:#e6e8eb;border:1px solid #2b3340;border-radius:14px;
      box-shadow:0 16px 48px rgba(0,0,0,.55);padding:12px;
      font:13px/1.6 system-ui,"Segoe UI",sans-serif}
    .m-composer .m-c-head{display:flex;justify-content:space-between;align-items:center;
      font-weight:700;margin-bottom:6px;cursor:move;user-select:none;
      padding-bottom:4px;border-bottom:1px solid rgba(255,255,255,.06)}
    .m-composer.dragging{opacity:.94;box-shadow:0 24px 64px rgba(0,0,0,.7)}
    .m-composer .m-c-x{cursor:pointer;color:#8b95a3;padding:0 4px;font-size:16px}
    .m-composer .m-c-quote{color:#8b95a3;font-size:12px;margin-bottom:8px;
      white-space:pre-wrap;word-break:break-word}
    .m-composer .m-c-text{width:100%;box-sizing:border-box;min-height:96px;resize:vertical;
      background:#0f1319;color:#e6e8eb;border:1px solid #2b3340;border-radius:8px;padding:8px;
      font:13px/1.6 inherit}
    .m-composer .m-c-row{display:flex;align-items:center;gap:8px;margin-top:8px}
    .m-composer .m-chip{padding:3px 12px;border-radius:999px;cursor:pointer;font-weight:600}
    .m-composer .m-atk{border:1px solid rgba(229,72,77,.55);color:#ff8f92;background:rgba(229,72,77,.10)}
    .m-composer .m-send{border:1px solid rgba(59,130,246,.55);color:#93c0ff;background:rgba(59,130,246,.12)}
    .m-composer .m-c-msg{color:#8b95a3;font-size:12px}
    .maggot-mask-row{display:flex;gap:8px;margin:6px 0 0}
    .maggot-mask-btn{font:11px/1.6 system-ui,sans-serif;padding:1px 8px;border-radius:99px;
      border:1px solid rgba(255,255,255,.22);background:rgba(255,255,255,.06);
      color:#c9d1d9;cursor:pointer}
    .maggot-mask-btn:hover{border-color:#3b82f6;color:#fff}
  `;

  function ensureStyle() {
    if (document.getElementById("maggot-style")) return;
    const style = document.createElement("style");
    style.id = "maggot-style";
    style.textContent = BADGE_STYLE;
    (document.head || document.documentElement).appendChild(style);
  }

  // 标签 → 颜色类名（跟软件里的 LABEL_KEYS 一致）
  const LABEL_CLASS = {
    顺蛆: "m-shun",
    劳保: "m-laobao",
    自恨: "m-zihen",
    粉蛆: "m-fen",
    仇恨: "m-chou",
  };

  function chip(text, className) {
    const span = document.createElement("span");
    span.className = "m-chip " + className;
    span.textContent = text;
    return span;
  }

  // shadow DOM 里的元素拿不到页面样式表，B站 只能内联样式
  const INLINE = {
    maggot: "display:inline-flex;align-items:center;gap:4px;margin-left:8px;vertical-align:middle;font:600 11px/1.55 system-ui,sans-serif;white-space:nowrap",
    "m-score": "color:#e6e8eb;font-weight:700",
    "m-chip": "padding:0 7px;border-radius:999px;font-weight:500",
    "m-block": "background:rgba(229,72,77,.16);color:#ff8f92",
    "m-review": "background:rgba(245,165,36,.16);color:#ffc466",
    "m-safe": "background:rgba(59,165,93,.16);color:#7ee2a1",
    "m-locked": "background:rgba(255,212,121,.16);color:#ffd479",
    "m-shun": "background:rgba(255,140,90,.10);color:#ff9d6e",
    "m-laobao": "background:rgba(59,130,246,.10);color:#93c0ff",
    "m-zihen": "background:rgba(160,110,240,.10);color:#c9a6ff",
    "m-fen": "background:rgba(245,165,36,.10);color:#ffc466",
    "m-chou": "background:rgba(229,72,77,.10);color:#ff9ea1",
    "m-del": "cursor:pointer;padding:0 6px;border-radius:999px;border:1px solid rgba(229,72,77,.55);color:#ff8f92;background:rgba(229,72,77,.08);font-weight:500",
    "m-ai": "cursor:pointer;padding:0 6px;border-radius:999px;border:1px solid rgba(160,110,240,.5);color:#c9a6ff;background:rgba(160,110,240,.10);font-weight:600",
    "m-reply": "cursor:pointer;padding:0 6px;border-radius:999px;border:1px solid rgba(59,130,246,.5);color:#93c0ff;background:rgba(59,130,246,.10);font-weight:500",
    "m-airesult": "padding:0 6px;border-radius:999px;background:rgba(160,110,240,.16);color:#d7c2ff;font-weight:600",
  };

  function styleBadge(el) {
    const decl = (node) => {
      const classes = String(node.className || "").split(/\s+/).filter(Boolean);
      const parts = [];
      if (classes.includes("maggot-badge")) parts.push(INLINE.maggot);
      for (const c of classes) {
        if (c !== "maggot-badge") parts.push(INLINE[c] || "");
      }
      return parts.filter(Boolean).join(";");
    };
    el.setAttribute("style", decl(el));
    for (const child of el.querySelectorAll("*")) {
      child.setAttribute("style", decl(child));
    }
  }

  function badgeFor(r) {
    const el = document.createElement("span");
    el.className = "maggot-badge";

    if (!r || r.score <= 0) {
      el.appendChild(chip("安全", "m-safe"));
      el.title = "蛆虫扫地机：没有命中任何敏感词";
      if (PLATFORM === "bilibili") styleBadge(el);
      return el;
    }

    const score = document.createElement("span");
    score.className = "m-score";
    score.textContent = r.score.toFixed(1);
    el.appendChild(score);

    if (r.suggested === "block") el.appendChild(chip("建议拉黑", "m-block"));
    else if (r.suggested === "review") el.appendChild(chip("待复核", "m-review"));

    (r.labels || []).forEach((label) => {
      el.appendChild(chip(label, LABEL_CLASS[label] || "m-laobao"));
    });

    if (r.locked) el.appendChild(chip("不可忽略", "m-locked"));

    el.title = `蛆虫扫地机：${r.score} 分${r.locked ? "（不可忽略）" : ""}`;
    if (PLATFORM === "bilibili") styleBadge(el);
    return el;
  }

  // 打码只改文本节点，**不碰 <a>**：
  // 把整段 textContent 重写会把推文里的链接（<a href>）一起干掉，
  // 链接就变成不可点的纯文字了。所以这里按文本节点逐个替换，
  // 链接、@提及、emoji 图片全部原样留着。
  const MASK_STATE = new WeakMap(); // textEl -> [[node, 原文], ...]

  function maskTextNodes(textEl, floor) {
    const nodes = [];
    (function walk(node) {
      for (const child of Array.from(node.childNodes)) {
        if (child.nodeType === 3) {
          nodes.push(child);
        } else if (child.nodeType === 1) {
          const tag = child.tagName;
          if (tag === "A" || tag === "IMG" || tag === "BR") continue; // 链接/图标/换行不动
          walk(child);
        }
      }
      // ★ 影子里面的文字既不在 childNodes 里，也不在 textContent 里。
      // B 站楼中楼的正文就挂在 bili-rich-text 的 shadowRoot 下（p > span），
      // 不钻进去的话胶囊画得出来、脱敏一个字都改不到。
      if (node.shadowRoot) walk(node.shadowRoot);
    })(textEl);

    const changed = [];
    for (const node of nodes) {
      const before = node.nodeValue || "";
      const after = maskText(before, floor);
      if (after !== before) {
        changed.push([node, before]);
        node.nodeValue = after;
      }
    }
    return changed;
  }

  function applyMask(unit, r) {
    if (!r || !r.masked) return;
    const textEl = PLATFORM === "bilibili" ? biliBodyEl(unit) : ownQuery(unit, TEXT_SEL);
    if (!textEl) return;
    if (MASK_STATE.has(textEl)) return; // 已经处理过（不管有没有真的打码）
    // 用和 maskText 同一个来源比较：正文纯文本没变化就别动 DOM
    const plain = PLATFORM === "bilibili" ? deepText(textEl) : textEl.innerText || textEl.textContent || "";
    if (r.masked === plain || r.masked === plain.trim()) {
      MASK_STATE.set(textEl, []);
      return;
    }

    const changed = maskTextNodes(textEl, r.maskFloor);
    MASK_STATE.set(textEl, changed);
    if (!changed.length) return;

    const row = document.createElement("div");
    row.className = "maggot-mask-row";
    const btn = document.createElement("button");
    btn.className = "maggot-mask-btn";
    btn.textContent = "显示原文";
    let hidden = true;
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      for (const [node, before] of changed) {
        node.nodeValue = hidden ? before : maskText(before, r.maskFloor);
      }
      hidden = !hidden;
      btn.textContent = hidden ? "显示原文" : "还原脱敏";
    });
    row.appendChild(btn);
    if (PLATFORM === "bilibili") {
      // 「显示原文」放在正文块（#content）后面；塞进 #contents 里会跑到句子中间
      // ★ 用 parentNode 而不是 parentElement：#content 常常是 shadow root 的
      //   直接子节点，那时 parentElement 是 null（父节点是 ShadowRoot，不是元素），
      //   判断 parentElement 就会整条落到下面那个兜底分支里 ——
      //   表现就是「显示原文」四个字插进了正文句子中间。
      const view = biliContentView(unit);
      if (view && view.parentNode) {
        view.parentNode.insertBefore(row, view.nextSibling);
        return;
      }
    }
    (textEl.parentElement || textEl).appendChild(row);
  }

  // ———————— 防网暴模式 ————————
  // 开了以后：内容先全盖成 ***，再按「本地 / AI / 双模式」并发打分，
  // 只有判成「安全」的才自动揭开；其余留着 *** 让你自己点开。
  const SHIELD_SAFE_SCORE = 2.0; // 低于这个分数、且没有任何标签 = 安全
  const SHIELD_CONCURRENCY = 3; // AI 请求并发数
  let shieldOn = cfgGet("shield") === true;
  let shieldMode = String(cfgGet("shieldMode") || "local");
  const shieldQueue = [];
  let shieldActive = 0;
  let shieldStats = { queued: 0, safe: 0, hidden: 0 };

  function shieldTextEl(unit) {
    if (PLATFORM === "bilibili") return biliBodyEl(unit);
    return ownQuery(unit, TEXT_SEL) || unit.querySelector(TEXT_SEL);
  }

  function revealUnit(unit) {
    const st = unit.__shield;
    if (!st) return;
    try {
      st.el.style.color = "";
      st.el.style.textShadow = "";
      st.el.style.cursor = "";
    } catch (e) {
      /* 节点可能已经被 React 换掉 */
    }
    if (st.onText) {
      try {
        st.el.removeEventListener("click", st.onText);
      } catch (e) {
        /* 忽略 */
      }
    }
    if (st.chip && st.chip.parentNode) st.chip.parentNode.removeChild(st.chip);
    unit.__shield = null;
    unit.__shieldRevealed = true;
  }

  function hideUnit(unit) {
    if (!shieldOn || !unit || unit.__shield || unit.__shieldRevealed) return;
    const el = shieldTextEl(unit);
    if (!el) return;
    const chip = document.createElement("span");
    chip.className = "m-shield-chip";
    chip.textContent = "*** 点击展开";
    chip.title = "防网暴模式：内容先遮住，点一下看原文";
    chip.style.cssText =
      "display:inline-block;margin:2px 0;padding:1px 10px;border-radius:999px;cursor:pointer;" +
      "font:600 12px/1.9 system-ui,'Segoe UI',sans-serif;color:#c9d1d9;" +
      "background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.22)";
    const reveal = (e) => {
      if (e) {
        e.preventDefault();
        e.stopPropagation();
      }
      revealUnit(unit);
    };
    chip.addEventListener("click", reveal);
    // 正文本身也能点（字是透明的），但别抢链接的点击
    const onText = (e) => {
      if (e.target && e.target.closest && e.target.closest("a")) return;
      reveal(e);
    };
    el.addEventListener("click", onText);
    el.style.color = "transparent";
    el.style.textShadow = "0 0 7px rgba(230,232,235,.85)";
    el.style.cursor = "pointer";
    const parent = el.parentNode;
    if (parent && parent.insertBefore) parent.insertBefore(chip, el);
    unit.__shield = { el, chip, onText };
  }

  function shieldLocalVerdict(text) {
    try {
      const r = scoreText(text);
      return { safe: r.score < SHIELD_SAFE_SCORE && !(r.labels || []).length };
    } catch (e) {
      return { safe: false };
    }
  }

  async function shieldAiVerdict(text) {
    const res = await sendBg({
      type: "maggot-llm",
      action: "classify",
      text: text.slice(0, 1500),
    });
    if (!res || !res.ok) return { safe: false, failed: true };
    return {
      safe: Number(res.score || 0) < SHIELD_SAFE_SCORE && !(res.labels || []).length,
    };
  }

  async function scoreShieldUnit(unit) {
    // 注意：这里不能用 textOf(unit) —— 正文可能已经被 applyMask 脱敏成
    // 「你脑***才这么想」，再拿去打分会命中不了原词，于是把骂人的判成安全。
    const text = String(unit.__shieldText || "").trim();
    if (!text) {
      hideUnit(unit);
      shieldStats.hidden += 1;
      updatePanel();
      return;
    }
    let local = null;
    let ai = null;
    if (shieldMode === "local" || shieldMode === "both") local = shieldLocalVerdict(text);
    // 双模式：本地已经判不安全就不用再花 AI 额度了
    if (shieldMode === "ai" || (shieldMode === "both" && local && local.safe)) {
      ai = await shieldAiVerdict(text);
    }
    const safe =
      shieldMode === "both"
        ? !!(local && local.safe && ai && ai.safe)
        : shieldMode === "ai"
          ? !!(ai && ai.safe)
          : !!(local && local.safe);
    if (safe) {
      revealUnit(unit);
      shieldStats.safe += 1;
    } else {
      hideUnit(unit);
      shieldStats.hidden += 1;
    }
    updatePanel();
  }

  function pumpShield() {
    while (shieldActive < SHIELD_CONCURRENCY && shieldQueue.length) {
      const unit = shieldQueue.shift();
      shieldActive += 1;
      scoreShieldUnit(unit)
        .catch(() => {
          /* 单条失败不影响别的 */
        })
        .finally(() => {
          shieldActive -= 1;
          pumpShield();
        });
    }
  }

  // 拿「没被脱敏的原文本」：优先用采集到的那份（seen），再退回 DOM
  function originalTextOf(unit) {
    try {
      const id = statusOf(unit).id;
      const item = id ? seen.get(id) : null;
      if (item && item.text) return String(item.text);
    } catch (e) {
      /* statusOf 拿不到就用 DOM */
    }
    const el = shieldTextEl(unit);
    if (!el) return "";
    const raw = PLATFORM === "bilibili" ? deepText(el) : el.innerText || el.textContent || "";
    return String(raw || "").trim();
  }

  function queueShield(unit, text) {
    if (!shieldOn || !unit || unit.__shieldQueued || unit.__shieldRevealed) return;
    unit.__shieldQueued = true;
    unit.__shieldText = text != null ? String(text) : originalTextOf(unit);
    hideUnit(unit); // 先盖住，不等打分
    shieldQueue.push(unit);
    shieldStats.queued += 1;
    pumpShield();
  }

  function revealAllUnits() {
    shieldQueue.length = 0;
    for (const unit of collectUnits()) {
      revealUnit(unit);
      unit.__shieldQueued = false;
    }
    updatePanel();
  }

  function applyShieldAll() {
    if (!shieldOn) {
      revealAllUnits();
      return;
    }
    shieldStats = { queued: 0, safe: 0, hidden: 0 };
    for (const unit of collectUnits()) {
      unit.__shieldQueued = false;
      unit.__shieldRevealed = false;
      queueShield(unit);
    }
    updatePanel();
  }

  // 胶囊挂在哪儿：依次尝试三种锚点，全失败才放弃。
  //   1. 昵称**右边**（用户要求的位置：跟着名字走，不另起一行）
  //   2. 本条自己的 <time> 所在行（详情页主楼头部可能没有 User-Name）
  //   3. 正文前面（保底：至少看得见）
  // 之前只认 User-Name，X 一改结构就整条没标记 —— 这就是「扫到 3 条、0 个胶囊」。
  function mountPoint(unit) {
    if (PLATFORM === "bilibili") {
      // 1. 昵称右边：插在昵称元素后面（`before: nameEl.nextSibling` 就是「紧跟其后」）。
      //    不能插进昵称那个 <a> 里面 —— 那样胶囊变成链接的一部分，点一下就跳走了。
      const nameEl = biliNameEl(unit);
      if (nameEl && nameEl.parentNode) {
        return { parent: nameEl.parentNode, before: nameEl.nextSibling };
      }
      // 2. 没有昵称才退到正文块（#content）前面
      const view = biliContentView(unit);
      // parentNode：见上面 applyMask 里的说明，#content 可能直接挂在 shadow root 上
      if (view && view.parentNode) return { parent: view.parentNode, before: view };
      // 3. 兜底：直接挂到卡片自己的 shadow root 里
      const cardRoot = unit.shadowRoot;
      if (cardRoot) return { parent: cardRoot, before: null };
      return null;
    }
    const name =
      ownQuery(unit, '[data-testid="User-Name"]') ||
      unit.querySelector('[data-testid="User-Name"]');
    // 优先贴在「@handle」右边 —— 用户要的是紧跟 ID，同一行；
    // 一行放不下时它自然换行（inline-flex），不会另起一块把正文挤下去。
    if (name) {
      for (const a of name.querySelectorAll('a[href^="/"]')) {
        const label = (a.textContent || "").trim();
        if (/^@[A-Za-z0-9_]{1,15}$/.test(label) && a.parentElement) {
          return { parent: a.parentElement, before: a.nextSibling };
        }
      }
    }
    if (name && name.parentElement) {
      // 跟不到 handle 就退回「跟在昵称块后面」
      return { parent: name.parentElement, before: name.nextSibling };
    }
    const time = ownTime(unit) || unit.querySelector("time");
    if (time) {
      const anchor = time.closest("a") || time;
      if (anchor.parentElement) return { parent: anchor.parentElement, before: null };
    }
    const text =
      ownQuery(unit, TEXT_SEL) ||
      unit.querySelector(TEXT_SEL);
    if (text && text.parentElement) {
      return { parent: text.parentElement, before: text };
    }
    return null;
  }

  function decorate(unit, r) {
    if (!unit || !r) return;
    ensureStyle();
    // 去重：记住「这条卡片上我自己画的胶囊」。还在页面上就跳过；
    // 被 React 换掉/删掉了就重画。
    // 不能用「单元里有没有 .maggot-badge」判断 —— 嵌套容器时胶囊会挂在单元外面，
    // 那样每轮扫描都查不到，于是每隔几秒多一个，堆成一列。
    const existing = unit.__maggotBadge;
    if (existing && existing.isConnected) return;
    // 只认「属于本单元」的胶囊：引用块里那个不算，否则转帖卡片会被误判成已画过
    if (!existing && ownQueryAll(unit, ".maggot-badge").length) return;
    const mount = mountPoint(unit);
    if (!mount) return;
    const badge = badgeFor(r);
    if (PLATFORM === "bilibili") addDeleteChip(badge, unit);
    addActionChips(badge, unit);
    if (mount.before) mount.parent.insertBefore(badge, mount.before);
    else mount.parent.appendChild(badge);
    unit.__maggotBadge = badge;
    unit.dataset.maggotDone = "1";
    if (r.score > 0) badged += 1;
    // 防网暴要先拿到**没脱敏**的原文，所以必须在 applyMask 之前排队
    if (shieldOn) queueShield(unit, textOf(unit).trim());
    applyMask(unit, r);
  }

  // ———————— 删评论（B站，只能删你有权限删的）————————
  // 权限判断：这是你的评论（member.mid == 我），或者你是这个视频的 UP 主
  // （卡片上有 __upMid）。真正的权限还是服务端说了算，这里只是别让按钮
  // 出现在明显删不掉的地方。
  let biliMyMid = "";
  let biliMidAsked = false;

  function sendBg(message) {
    if (typeof chrome === "undefined" || !chrome.runtime || !chrome.runtime.sendMessage) {
      return Promise.resolve({});
    }
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage(message, (res) => resolve(res || {}));
      } catch (e) {
        resolve({});
      }
    });
  }

  function askMyBiliMid() {
    if (biliMidAsked) return;
    biliMidAsked = true;
    sendBg({ type: "maggot-cookies", url: "https://www.bilibili.com/" }).then((res) => {
      const jar = (res && res.jar) || {};
      biliMyMid = String(jar.DedeUserID || "");
      if (biliMyMid) {
        // 知道我是谁了，下一轮扫描就能把「删除」补上
        scheduleScan();
      }
    });
  }

  function canDelete(card) {
    const d = biliData(card);
    if (!d || !d.rpid || !d.oid) return false;
    if (!biliMyMid) return false;
    const upMid = String(card.__upMid || "");
    if (d.mid && d.mid === biliMyMid) return true; // 自己的评论
    if (upMid && upMid === biliMyMid) return true; // 自己视频下的评论
    return false;
  }

  function addDeleteChip(badge, card) {
    if (!badge || !canDelete(card)) return;
    if (badge.querySelector(".m-del")) return;
    const btn = document.createElement("span");
    btn.className = "m-chip m-del";
    btn.textContent = "删除";
    btn.title = "删除这条评论（会再确认一次）";
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      deleteReplyFlow(card, badge);
    });
    badge.appendChild(btn);
    styleBadge(badge);
  }

  // ———————— AI 判定 / 回复（可选，接大模型）————————
  let llmCfg = null; // null = 还没读；{} = 没配置

  function loadLlmCfg() {
    return sendBg({ type: "maggot-llm-config" }).then((res) => {
      llmCfg = (res && res.config) || {};
      return llmCfg;
    });
  }

  function llmReady() {
    return !!(llmCfg && llmCfg.enabled && llmCfg.api_key && llmCfg.model && llmCfg.base_url);
  }

  function addActionChips(badge, unit) {
    if (!badge) return;
    if (!badge.querySelector(".m-ai")) {
      const ai = document.createElement("span");
      ai.className = "m-chip m-ai";
      ai.textContent = "AI";
      ai.title = "用大模型判断这条（设置里先配好模型）";
      ai.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        aiJudge(unit, badge, ai);
      });
      badge.appendChild(ai);
    }
    if (!badge.querySelector(".m-reply")) {
      const rp = document.createElement("span");
      rp.className = "m-chip m-reply";
      rp.textContent = "回复";
      rp.title = "写一句回复（可以让 AI 帮你写）";
      rp.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        openComposer(unit, rp);
      });
      badge.appendChild(rp);
    }
    styleBadge(badge);
    maybeAutoAi(unit, badge);
  }

  // —— 自动判定：开了开关就对新卡片排队跑一次（同一页限量，别把额度烧光）——
  let autoAiLeft = 0;
  let autoAiBusy = false;

  function maybeAutoAi(unit, badge) {
    if (!llmCfg || !llmCfg.enabled || !llmCfg.auto_ai) return;
    if (unit.dataset.maggotAi === "1") return;
    const cap = Number(llmCfg.auto_ai_limit || 0) || 15;
    if (autoAiLeft <= 0) autoAiLeft = cap;
    if (autoAiLeft <= 0 || autoAiBusy) return;
    unit.dataset.maggotAi = "1";
    autoAiLeft -= 1;
    autoAiBusy = true;
    setTimeout(() => {
      const chip = badge.querySelector(".m-ai");
      aiJudge(unit, badge, chip || badge).finally(() => {
        autoAiBusy = false;
      });
    }, 400);
  }

  async function aiJudge(unit, badge, chip) {
    if (!llmCfg) await loadLlmCfg();
    if (!llmReady()) {
      setNotice("还没配置大模型：点面板上的 ⚙ 填接口地址 / Key / 模型", 6000);
      return;
    }
    const text = textOf(unit).trim();
    if (!text) return;
    const old = chip.textContent;
    chip.textContent = "…";
    const res = await sendBg({ type: "maggot-llm", action: "classify", text });
    chip.textContent = old;
    if (!res || !res.ok) {
      setNotice("AI 判定失败：" + ((res && res.message) || "未知错误"), 8000);
      return;
    }
    const labels = (res.labels || []).join("/");
    let out = badge.querySelector(".m-airesult");
    if (!out) {
      out = document.createElement("span");
      out.className = "m-airesult";
      badge.appendChild(out);
    }
    out.textContent = `AI ${Number(res.score || 0).toFixed(1)}${labels ? " " + labels : ""}`;
    out.title = res.reason || "";
    styleBadge(badge);
  }

  // —— 收集上下文：让 AI 知道这串对话在争什么，别站错边 ——
  // 推特上「父推文 / 父父推文 / 主帖」都在页面上（帖子详情页是按顺序排的），
  // B 站上则有 视频标题 + 楼主评论 + 楼中楼的父评论（main.js 抄好的 data-maggot-*）。
  function closestThread(node) {
    let cur = node;
    while (cur) {
      const tag = cur.tagName ? String(cur.tagName).toLowerCase() : "";
      if (tag === "bili-comment-thread-renderer") return cur;
      cur = cur.parentNode || cur.host || null;
    }
    return null;
  }

  function biliCardByAttr(attr, value) {
    for (const card of biliCards()) {
      if (card.getAttribute && card.getAttribute(attr) === String(value)) return card;
    }
    return null;
  }

  function collectThreadContext(unit) {
    const out = [];
    const push = (role, author, text) => {
      const clean = String(text || "")
        .replace(/\s+/g, " ")
        .trim();
      if (!clean) return;
      out.push({
        role,
        author: String(author || "").replace(/^@/, ""),
        text: clean.slice(0, 600),
      });
    };

    if (PLATFORM === "bilibili") {
      const h1 = document.querySelector("h1.video-title, h1[title]");
      const title = h1 ? h1.getAttribute("title") || h1.textContent || "" : "";
      push("视频标题", "", title);
      const thread = closestThread(unit);
      if (thread) {
        const tops = deepAll(thread.shadowRoot || thread, "bili-comment-renderer");
        const top = tops[0];
        if (top && top !== unit) push("楼主评论", biliAuthor(top).name, textOf(top));
      }
      const parentId = unit.getAttribute && unit.getAttribute("data-maggot-parent");
      const myId = biliId(unit);
      if (parentId && parentId !== myId) {
        const parent = biliCardByAttr("data-maggot-rpid", parentId);
        if (parent && parent !== unit) {
          push("父评论（被回复的那条）", biliAuthor(parent).name, textOf(parent));
        }
      }
      return out;
    }

    // —— 推特 ——
    // 从目标往上按「Replying to @谁」逐级找：父推文 → 父父推文 → 主帖。
    // 时间线上这些卡片不一定连在一起，所以只认「作者对得上」的那几张。
    const all = collectUnits();
    const idx = all.indexOf(unit);
    if (idx <= 0) return out;
    const handlesOf = (node) => {
      const self = authorOf(node).screen_name;
      return replyToOf(node, self)
        .split(",")
        .filter(Boolean)
        .map((h) => h.toLowerCase());
    };

    const chain = [];
    let want = handlesOf(unit);
    for (let i = idx - 1; i >= 0 && chain.length < 3 && want.length; i -= 1) {
      const cand = all[i];
      const who = (authorOf(cand).screen_name || "").toLowerCase();
      if (!who || !want.includes(who)) continue;
      chain.unshift({ unit: cand, who, handles: handlesOf(cand) });
      want = chain[0].handles;
    }
    // 兜底：帖子详情页本身就按顺序排好，拿不到「Replying to」时取前面几条
    if (!chain.length && /\/status\/\d+/.test(location.pathname)) {
      for (let i = Math.max(0, idx - 3); i < idx; i += 1) {
        chain.push({ unit: all[i], who: authorOf(all[i]).screen_name, handles: [] });
      }
    }
    chain.forEach((item, i) => {
      const isDirectParent = i === chain.length - 1;
      const isRoot = i === 0 && !item.handles.length;
      const role = isDirectParent
        ? "父推文（被回复的那条）"
        : isRoot
          ? "主帖（整串对话的起点）"
          : "更上面的推文";
      push(role, item.who, textOf(item.unit));
    });
    return out;
  }

  function formatContext(list) {
    if (!list || !list.length) return "";
    return list
      .map((x, i) => `[${i + 1}] ${x.role}${x.author ? " @" + x.author : ""}：${x.text}`)
      .join("\n");
  }

  // —— 回复弹层 ——
  let composerEl = null;

  function closeComposer() {
    if (composerEl && composerEl.parentNode) composerEl.parentNode.removeChild(composerEl);
    composerEl = null;
  }

  function openComposer(unit, anchor) {
    closeComposer();
    const isBili = PLATFORM === "bilibili";
    const text = textOf(unit).trim();
    const wrap = document.createElement("div");
    wrap.className = "m-composer";
    const head = document.createElement("div");
    head.className = "m-c-head";
    const headText = document.createElement("span");
    headText.textContent = isBili ? "回复这条评论" : "回复这条推文";
    const closeBtn = document.createElement("span");
    closeBtn.className = "m-c-x";
    closeBtn.textContent = "×";
    closeBtn.title = "关闭";
    closeBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      closeComposer();
    });
    head.append(headText, closeBtn);

    const quote = document.createElement("div");
    quote.className = "m-c-quote";
    quote.textContent = text.slice(0, 120);

    const area = document.createElement("textarea");
    area.className = "m-c-text";
    area.placeholder = "写点什么…";

    const row = document.createElement("div");
    row.className = "m-c-row";
    const atk = document.createElement("span");
    atk.className = "m-chip m-atk";
    atk.textContent = "攻击";
    const send = document.createElement("span");
    send.className = "m-chip m-send";
    send.textContent = "发送";
    const msg = document.createElement("span");
    msg.className = "m-c-msg";

    atk.addEventListener("click", async () => {
      if (!llmCfg) await loadLlmCfg();
      if (!llmReady()) {
        msg.textContent = "先配置大模型";
        return;
      }
      // 先把上下文收集好（父推文 / 主帖 / 楼主评论），让 AI 明白在争什么
      const ctxList = collectThreadContext(unit);
      const ctx = formatContext(ctxList);
      msg.textContent = ctxList.length ? `让 AI 写…（带 ${ctxList.length} 段上文）` : "让 AI 写…";
      const res = await sendBg({ type: "maggot-llm", action: "attack", text, context: ctx });
      if (!res || !res.ok) {
        msg.textContent = "失败：" + ((res && res.message) || "未知");
        return;
      }
      area.value = res.text || "";
      msg.textContent = ctxList.length
        ? `已生成（读了 ${ctxList.length} 段上文），可改`
        : "已生成，可改";
    });

    send.addEventListener("click", async () => {
      const content = area.value.trim();
      if (!content) {
        msg.textContent = "内容是空的";
        return;
      }
      if (!isBili) {
        // 推特：先试着直接发送（点开回复框 → 填字 → 点发送）；
        // 不行再退回「复制 + 打开推文」
        msg.textContent = "尝试直接发送…";
        msg.textContent = "发送中…";
        const tried = await tryXReply(unit, content);
        if (tried.ok) {
          msg.textContent = tried.message || "已发送";
          setNotice("推特回复已提交");
          setTimeout(closeComposer, 900);
          return;
        }
        try {
          await navigator.clipboard.writeText(content);
          msg.textContent = `自动发送失败（${tried.message}）· 已复制，手动粘贴发送`;
        } catch (e) {
          msg.textContent = `自动发送失败（${tried.message}）· 复制也失败，请手动选中`;
        }
        // 不开新页面：要原帖点卡片上的「打开原帖」就行
        return;
      }
      const d = biliData(unit);
      if (!d) {
        msg.textContent = "拿不到这条的评论 id";
        return;
      }
      msg.textContent = "发送中…";
      const res = await pageBiliReply(d.rpid, d.oid, content);
      if (res && res.ok) {
        msg.textContent = res.message || "已发送";
        setNotice("回复已发出");
        setTimeout(closeComposer, 900);
        return;
      }
      // 发不出去（风控 / 权限 / 频率）：复制 + 自动点开回复框并填字，剩下你点发送
      msg.textContent = ((res && res.message) || "发送失败") + "，改用复制粘贴…";
      const fb = await biliFallbackCompose(unit, content);
      msg.textContent = fb.message;
      return;
    });

    row.append(atk, send, msg);
    wrap.append(head, quote, area, row);
    document.body.appendChild(wrap);
    composerEl = wrap;
    placeComposer(wrap, anchor, unit);
    makeDraggable(wrap, head);
    setTimeout(() => area.focus(), 60);
  }

  // 放在点击处旁边，但不压住那条评论：右 → 左 → 下方 → 上方，逐个试
  function placeComposer(wrap, anchor, unit) {
    const margin = 8;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const w = wrap.offsetWidth || 380;
    const h = wrap.offsetHeight || 220;
    const unitRect = unit && unit.getBoundingClientRect ? unit.getBoundingClientRect() : null;
    const aRect =
      anchor && anchor.getBoundingClientRect
        ? anchor.getBoundingClientRect()
        : unitRect || { left: vw / 2, top: vh / 2, right: vw / 2, bottom: vh / 2 };

    const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
    const candidates = [
      { left: aRect.right + margin, top: aRect.top },
      { left: aRect.left - w - margin, top: aRect.top },
      { left: aRect.left, top: (unitRect ? unitRect.bottom : aRect.bottom) + margin },
      { left: aRect.left, top: (unitRect ? unitRect.top : aRect.top) - h - margin },
    ];
    const overlapsUnit = (left, top) =>
      !!unitRect &&
      left < unitRect.right &&
      left + w > unitRect.left &&
      top < unitRect.bottom &&
      top + h > unitRect.top;

    let best = null;
    for (const c of candidates) {
      const left = clamp(c.left, margin, Math.max(margin, vw - w - margin));
      const top = clamp(c.top, margin, Math.max(margin, vh - h - margin));
      if (!overlapsUnit(left, top)) {
        best = { left, top };
        break;
      }
      if (!best) best = { left, top };
    }
    wrap.style.left = `${Math.round(best.left)}px`;
    wrap.style.top = `${Math.round(best.top)}px`;
  }

  function makeDraggable(wrap, handle) {
    let startX = 0;
    let startY = 0;
    let originLeft = 0;
    let originTop = 0;
    let dragging = false;

    const onMove = (e) => {
      if (!dragging) return;
      const w = wrap.offsetWidth;
      const h = wrap.offsetHeight;
      const left = Math.max(0, Math.min(window.innerWidth - w, originLeft + e.clientX - startX));
      const top = Math.max(0, Math.min(window.innerHeight - h, originTop + e.clientY - startY));
      wrap.style.left = `${Math.round(left)}px`;
      wrap.style.top = `${Math.round(top)}px`;
      e.preventDefault();
    };
    const onUp = () => {
      dragging = false;
      wrap.classList.remove("dragging");
      document.removeEventListener("mousemove", onMove, true);
      document.removeEventListener("mouseup", onUp, true);
    };

    handle.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      if (e.target && e.target.classList && e.target.classList.contains("m-c-x")) return;
      const rect = wrap.getBoundingClientRect();
      startX = e.clientX;
      startY = e.clientY;
      originLeft = rect.left;
      originTop = rect.top;
      dragging = true;
      wrap.classList.add("dragging");
      document.addEventListener("mousemove", onMove, true);
      document.addEventListener("mouseup", onUp, true);
      e.preventDefault();
    });
  }

  // —— 推特「直接发送」：点开回复框 → 粘贴 → 点发送 ——
  // X 没有稳定可用的公开接口，只能操纵 DOM：
  //   · 编辑框是 Draft.js / Lexical 的 contenteditable，
  //     只能靠 paste 事件或 execCommand('insertText') 更新内部状态
  //     （直接写 textContent 的话「回复」按钮会一直是灰的）
  //   · 卡片下面那个气泡按钮是 data-testid="reply"，点它才会挂出回复框
  function visible(el) {
    return !!(el && el.getClientRects().length);
  }

  function rectDist(a, b) {
    if (!a || !b) return 1e9;
    const ax = (a.left + a.right) / 2;
    const ay = (a.top + a.bottom) / 2;
    const bx = (b.left + b.right) / 2;
    const by = (b.top + b.bottom) / 2;
    return Math.hypot(ax - bx, ay - by);
  }

  function xEditorCandidates() {
    const sels = [
      '[data-testid^="tweetTextarea_"] [contenteditable="true"]',
      '.public-DraftEditor-content[contenteditable="true"]',
      '[role="textbox"][contenteditable="true"]',
      '[contenteditable="true"][data-contents="true"]',
      '[data-testid^="tweetTextarea_"]',
    ];
    const out = [];
    for (const sel of sels) {
      for (const el of document.querySelectorAll(sel)) {
        if (!visible(el)) continue;
        if (el.closest && el.closest(".m-composer")) continue;
        // ★ 只要「真的能编辑的那个元素」：[data-testid^="tweetTextarea_"] 往
        //   往挂在**外壳**上，里面才是 Draft/Lexical 的 contenteditable。
        //   把外壳当编辑框，最后兜底写 textContent 会把里面的编辑器整个冲掉。
        let target = el;
        if (!el.isContentEditable && el.tagName !== "TEXTAREA") {
          const inner = el.querySelector('[contenteditable="true"]');
          if (!inner) continue;
          target = inner;
        }
        if (out.indexOf(target) < 0) out.push(target);
      }
    }
    return out;
  }

  // 编辑框要挑「属于这条推文」的那个：优先在 unit 里面找，
  // 找不到才按距离退而求其次（详情页的回复框有时挂在 article 外面）。
  // ★ 不能无条件用「页面上最后一个可见编辑框」—— 同屏有两条推文时，
  //   会把字写进别人那个开着的回复框里。
  function xEditorsIn(unit) {
    const all = xEditorCandidates();
    if (!unit) return [];
    const inner = all.filter((el) => {
      try {
        return unit.contains(el) || el.closest("article") === unit;
      } catch (e) {
        return false;
      }
    });
    return inner;
  }

  function xEditor(unit) {
    const own = xEditorsIn(unit);
    if (own.length) return own[own.length - 1];
    const all = xEditorCandidates();
    if (!all.length) return null;
    const base = unit && unit.getBoundingClientRect ? unit.getBoundingClientRect() : null;
    let best = null;
    let bestDist = Infinity;
    for (const el of all) {
      const d = rectDist(el.getBoundingClientRect(), base);
      if (d < bestDist) {
        bestDist = d;
        best = el;
      }
    }
    return best;
  }

  function xSendButton(unit, editor) {
    // 1) 先去编辑器所在的那个「回复框容器」里找发送按钮（最准）
    let box = editor;
    for (let i = 0; i < 7 && box; i += 1) {
      const btn = box.querySelector(
        '[data-testid="tweetButtonInline"], [data-testid="tweetButton"]'
      );
      if (btn && visible(btn)) return btn;
      box = box.parentElement;
    }
    // 2) 再按 data-testid 全局找，取离这条推文最近的
    for (const id of ["tweetButtonInline", "tweetButton"]) {
      const list = Array.from(document.querySelectorAll(`[data-testid="${id}"]`)).filter(visible);
      if (list.length) {
        const base = unit && unit.getBoundingClientRect ? unit.getBoundingClientRect() : null;
        list.sort(
          (a, b) => rectDist(a.getBoundingClientRect(), base) - rectDist(b.getBoundingClientRect(), base)
        );
        return list[0];
      }
    }
    // 3) 最后兜底：容器里写着「回复 / Reply」的按钮
    box = editor;
    for (let i = 0; i < 6 && box; i += 1) {
      const btn = Array.from(box.querySelectorAll('[role="button"], div, span')).find((el) => {
        const t = (el.textContent || "").trim();
        return (
          (t === "回复" || t === "Reply") &&
          visible(el) &&
          el.getAttribute("aria-disabled") !== "true"
        );
      });
      if (btn) return btn;
      box = box.parentElement;
    }
    return null;
  }

  function xButtonEnabled(btn) {
    if (!btn) return false;
    if (btn.disabled) return false;
    if (btn.getAttribute("aria-disabled") === "true") return false;
    return true;
  }

  function xPointAt(el) {
    const r = el.getBoundingClientRect();
    const x = r.left + Math.min(20, r.width / 2);
    const y = r.top + Math.min(12, r.height / 2);
    for (const type of ["mousedown", "mouseup", "click"]) {
      try {
        el.dispatchEvent(
          new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y, button: 0 })
        );
      } catch (e) {
        /* ignore */
      }
    }
  }

  // 优先 paste 事件（最像真人，Lexical/Draft 都认），再退 insertText
  function xFill(editor, text) {
    // 只往真正的编辑区写：外壳 div 上写 textContent 会把里面的编辑器整个冲掉
    const editable = editor && (editor.isContentEditable || editor.tagName === "TEXTAREA");
    if (!editable) return false;
    editor.focus();
    try {
      const sel = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(editor);
      range.collapse(false);
      sel.removeAllRanges();
      sel.addRange(range);
    } catch (e) {
      /* 选不中就靠 focus 的默认光标 */
    }
    const check = () => (editor.textContent || "").replace(/\s+/g, "").length >= 2;

    try {
      const dt = new DataTransfer();
      dt.setData("text/plain", text);
      editor.dispatchEvent(
        new ClipboardEvent("paste", { bubbles: true, cancelable: true, clipboardData: dt })
      );
    } catch (e) {
      /* 有些环境不给构造 ClipboardEvent */
    }
    if (check()) return true;
    try {
      document.execCommand("insertText", false, text);
    } catch (e) {
      /* ignore */
    }
    if (check()) return true;
    // 最后兜底：直接写 textContent 再补一个 input 事件（只在 contenteditable 上做）
    if (editor.isContentEditable) {
      try {
        editor.textContent = text;
        editor.dispatchEvent(new InputEvent("input", { bubbles: true, data: text }));
      } catch (e) {
        /* ignore */
      }
    }
    return check();
  }

  async function tryXReply(unit, content) {
    // 1) 这条推文自己已经开着回复框就直接用
    //    （再点一次 reply 反而可能把它收起来）
    let editor = xEditorsIn(unit).slice(-1)[0] || null;
    let clickedReply = false;
    if (!editor) {
      const replyBtn =
        ownQuery(unit, '[data-testid="reply"]') ||
        ownQuery(unit, '[data-testid="reply_btn"]') ||
        ownQuery(unit, '[aria-label="Reply"], [aria-label="回复"]');
      if (replyBtn) {
        xPointAt(replyBtn);
        clickedReply = true;
      }
      for (let i = 0; i < 15; i += 1) {
        await sleep(200);
        editor = xEditorsIn(unit).slice(-1)[0] || null;
        if (editor) break;
      }
    }
    if (!editor) {
      const n = xEditorCandidates().length;
      return {
        ok: false,
        message: clickedReply
          ? `点了回复按钮但没等到这条的编辑框（页面上有 ${n} 个编辑框，都不是它的）`
          : "没找到回复按钮，也没找到编辑框",
      };
    }
    // 2) 聚焦 + 把光标放到末尾，再灌字
    xPointAt(editor);
    if (!xFill(editor, content)) {
      return { ok: false, message: "编辑框不认程序输入（粘贴和 insertText 都没生效）" };
    }
    await sleep(350);
    // 3) 等发送按钮变成可点再点（用编辑器同一个容器里的那个）
    let clicked = false;
    for (let i = 0; i < 20; i += 1) {
      const btn = xSendButton(unit, editor);
      if (xButtonEnabled(btn)) {
        xPointAt(btn);
        clicked = true;
        break;
      }
      await sleep(200);
    }
    if (!clicked) return { ok: false, message: "发送按钮一直不可点（可能被限流或未登录）" };
    // 4) 确认：编辑框消失或清空就算发出去
    for (let i = 0; i < 12; i += 1) {
      await sleep(250);
      const still = document.contains(editor) ? editor : null;
      if (!still || !(still.textContent || "").trim()) return { ok: true, message: "已发送" };
    }
    return { ok: true, message: "已点发送（去页面确认一下）" };
  }

  // —— B 站发送失败时的兜底：复制 + 点开这条的回复框 + 把话填进去 ——
  function deepAll(root, sel) {
    const out = [];
    (function walk(node, depth) {
      if (!node || depth > 8) return;
      try {
        out.push.apply(out, node.querySelectorAll(sel));
      } catch (e) {
        /* 老浏览器忽略 */
      }
      const kids = node.querySelectorAll("*");
      for (let i = 0; i < kids.length; i += 1) {
        if (kids[i].shadowRoot) walk(kids[i].shadowRoot, depth + 1);
      }
    })(root, 0);
    return out;
  }

  function findReplyButton(unit) {
    const nodes = deepAll(unit.shadowRoot || unit, "div,span,button,a");
    for (const node of nodes) {
      if (node.classList && node.classList.contains("m-chip")) continue;
      const label = (node.textContent || "").trim();
      if (label !== "回复") continue;
      const rect = node.getBoundingClientRect();
      if (rect.width < 6 || rect.height < 6) continue;
      return node;
    }
    return null;
  }

  function findBiliEditor(unit) {
    const root = unit.shadowRoot || unit;
    const scopes = [root, document];
    for (const scope of scopes) {
      const list = deepAll(scope, 'textarea, div[contenteditable="true"], [contenteditable=""]');
      for (const el of list) {
        if (!el.getClientRects().length) continue;
        if (el.closest && el.closest(".m-composer")) continue;
        return el;
      }
    }
    return null;
  }

  async function biliFallbackCompose(unit, content) {
    let copied = false;
    try {
      await navigator.clipboard.writeText(content);
      copied = true;
    } catch (e) {
      copied = false;
    }
    const btn = findReplyButton(unit);
    if (btn) {
      try {
        btn.click();
      } catch (e) {
        /* 点不动就算了 */
      }
    }
    let editor = null;
    for (let i = 0; i < 15; i += 1) {
      await sleep(200);
      editor = findBiliEditor(unit);
      if (editor) break;
    }
    if (!editor) {
      return {
        ok: false,
        message: copied ? "发送失败，已复制（没找到回复框，手动点「回复」再粘）" : "发送失败，也没复制成功",
      };
    }
    try {
      editor.focus();
      if (editor.tagName === "TEXTAREA") {
        const setter = Object.getOwnPropertyDescriptor(
          HTMLTextAreaElement.prototype,
          "value"
        ).set;
        setter.call(editor, content);
        editor.dispatchEvent(new Event("input", { bubbles: true }));
      } else {
        document.execCommand("selectAll", false, null);
        document.execCommand("insertText", false, content);
      }
    } catch (e) {
      return { ok: false, message: "已复制，但自动填字失败，请手动 Ctrl+V" };
    }
    return {
      ok: true,
      message: "发送失败，已复制并填进回复框 —— 检查一下再点发送",
    };
  }

  // —— B 站发评论：在**页面里**直接发 ——
  // 走后台 service worker 会被 B 站判成 412（Origin 成了 chrome-extension://，
  // 而且禁改 Referer）。页面里 fetch 的 Origin/Referer 天然就是 www.bilibili.com。
  async function pageBiliReply(rpid, oid, text) {
    const jct = (document.cookie.match(/(?:^|;\s*)bili_jct=([^;]+)/) || [])[1] || "";
    if (!jct) return { ok: false, message: "页面里读不到 bili_jct，先确认已登录 B 站" };
    const body = new URLSearchParams({
      oid: String(oid),
      type: "1",
      root: String(rpid),
      parent: String(rpid),
      message: text,
      plat: "1",
      gaia_source: "main_web",
      csrf: decodeURIComponent(jct),
    });
    let res;
    try {
      res = await fetch("https://api.bilibili.com/x/v2/reply/add", {
        method: "POST",
        credentials: "include",
        headers: { "content-type": "application/x-www-form-urlencoded" },
        body: body.toString(),
      });
    } catch (e) {
      return { ok: false, message: "请求失败：" + ((e && e.message) || e) };
    }
    let data = null;
    try {
      data = await res.json();
    } catch (e) {
      return { ok: false, message: `HTTP ${res.status}（没返回 JSON，多半被风控了）` };
    }
    if (data && data.code === 0) return { ok: true, message: "已发送" };
    const map = {
      "-101": "没登录（cookie 过期了）",
      "-111": "csrf 校验失败",
      "-403": "被限制了，发不出去",
      12002: "评论功能已关闭 / 评论不存在",
      12015: "需要先绑定手机号",
      12016: "被拉黑或权限不够",
    };
    return {
      ok: false,
      message: map[String(data && data.code)] || (data && data.message) || "发送失败",
    };
  }

  async function deleteReplyFlow(card, badge) {
    const d = biliData(card);
    if (!d) return;
    const old = badge && badge.querySelector(".m-del");
    if (old) old.textContent = "删除中…";
    const res = await sendBg({
      type: "maggot-bili-delete",
      rpid: d.rpid,
      oid: d.oid,
      type: d.type,
    });
    if (res && res.ok) {
      // 从页面上抹掉，等 B 站自己刷新也行，但立刻消失更直观
      try {
        const cardEl = card;
        cardEl.style.transition = "opacity .25s";
        cardEl.style.opacity = "0";
        setTimeout(() => {
          if (cardEl.parentNode) cardEl.parentNode.removeChild(cardEl);
        }, 260);
      } catch (e) {
        /* 删不掉 DOM 就留着，反正服务端已经删了 */
      }
      setNotice("已删除这条评论");
      return;
    }
    const msg = (res && res.message) || "删除失败";
    if (old) old.textContent = "删除";
    setNotice("删除失败：" + msg, 8000);
  }

  // ———————— 本地判定引擎（脱机，不依赖本机软件）————————
  // 词表在文件顶部的 LEXICON 块里（由 tools/gen_js_lexicon.py 从 Python 侧生成）。
  // 这里把 classify.py / mask.py 的算法照搬了一份，保证页面上的分数和软件里一致。
  const ZW_RE = /[\u200b-\u200f\u2060\ufeff]/g;
  const SQUEEZE_RE = /[\s\u200b-\u200f\u2060\ufeff.,:;!?，。、：；！？*\-_·~`'"“”‘’|/\\()[\]{}<>]+/g;
  const RE_ESC = /[.*+?^${}()|[\]\\]/g;

  function escRe(text) {
    return String(text).replace(RE_ESC, "\\$&");
  }

  function normText(text) {
    return String(text || "").normalize("NFKC").toLowerCase().replace(ZW_RE, "");
  }

  function squeezeText(text) {
    return text.replace(SQUEEZE_RE, "");
  }

  // 中文词允许中间夹分隔符：跨 畜 / 跨.畜 / 跨*畜
  function looseSource(pattern) {
    const chars = Array.from(pattern).filter((c) => !/\s/.test(c));
    if (chars.length < 2) return null;
    if (chars.every((c) => c.charCodeAt(0) < 128 && /[0-9a-z]/i.test(c))) return null;
    return chars.map(escRe).join("[\\s.\\-_*·\\u200b]*");
  }

  function matchEntry(entry, norm, squeezed) {
    if (!entry.p) return null;
    const kind = entry.k;
    if (kind === "substring") {
      const needle = entry.p.toLowerCase();
      return norm.includes(needle) || squeezed.includes(needle) ? entry.p : null;
    }
    let rx;
    try {
      rx =
        kind === "word"
          ? new RegExp(`(?<![0-9a-z])${escRe(entry.p)}(?![0-9a-z])`, "i")
          : new RegExp(entry.p, "i");
    } catch (e) {
      return null;
    }
    const hit = norm.match(rx) || (kind === "regex" ? squeezed.match(rx) : null);
    return hit ? hit[0] : null;
  }

  // —— 攻击语气（跟 classify.aggression 同一套词表）——
  const AG_ADDRESS = ["你", "妳", "你们", "恁"];
  const AG_STRONG = [
    "滚", "闭嘴", "爬开", "爬", "别叫", "少叫", "收声", "去死",
    "恶心", "恶臭", "晦气", "下贱", "变态", "什么东西", "什么货色",
    "也配", "装什么", "贱", "低能", "臭",
  ];
  const AG_CONTEMPT = ["就这", "笑死", "急了", "破防", "装", "收收味", "什么玩意"];
  const AG_NOUN = ["狗", "蛆", "畜", "÷", "➗"];

  function aggression(text) {
    let score = 0;
    const why = [];
    if (AG_ADDRESS.some((w) => text.includes(w))) {
      score += 0.8;
      why.push("指着人说");
    }
    const strong = AG_STRONG.filter((w) => text.includes(w));
    if (strong.length) {
      score += Math.min(2.5, 1.6 + 0.3 * (strong.length - 1));
      why.push(`攻击词「${strong[0]}」`);
    }
    const contempt = AG_CONTEMPT.filter((w) => text.includes(w));
    if (contempt.length) {
      score += 1.0;
      why.push(`轻蔑「${contempt[0]}」`);
    }
    for (const whistle of ["跨出", "跨区"]) {
      if (AG_NOUN.some((n) => text.includes(whistle + n))) {
        score += 1.5;
        why.push(`「${whistle}」当名词骂`);
        break;
      }
    }
    if ((text.match(/？/g) || []).length >= 2 || (text.match(/\?/g) || []).length >= 2 || text.includes("！！")) {
      score += 0.5;
      why.push("反问/感叹");
    }
    return [score, why];
  }

  const W = LEX_WEIGHTS;

  function scoreText(text) {
    const norm = normText(text);
    const squeezed = squeezeText(norm);
    const best = {}; // category -> {entry, weight, hit}
    for (const entry of LEXICON) {
      const hit = matchEntry(entry, norm, squeezed);
      if (!hit) continue;
      let weight = entry.t === "opinion" ? entry.w * W.opinion : entry.w;
      if (entry.k === "substring" && squeezed.includes(entry.p.toLowerCase()) && !norm.includes(entry.p.toLowerCase())) {
        weight += 0.5; // 隔字符命中 = 刻意绕词
      }
      const current = best[entry.c];
      if (!current || weight > current.weight) best[entry.c] = { entry, weight, hit };
    }

    let harassment = 0;
    let opinion = 0;
    let locked = false;
    const labels = [];
    const categories = new Set();

    for (const key of Object.keys(best)) {
      const { entry, weight } = best[key];
      categories.add(entry.c);
      if (entry.t === "opinion") opinion += weight;
      else harassment += weight;
      if (entry.l && !labels.includes(entry.l)) labels.push(entry.l);
    }

    const values = Object.values(best);
    const weak = values.filter(
      (v) => v.entry.w < 2 && ["transphobia", "nationalism", "nationalist_slur"].includes(v.entry.c)
    );
    const strong = values.filter((v) => v.entry.t === "harassment" && v.entry.w >= 2);

    if (weak.length && strong.length) {
      harassment += W.dogwhistle;
      locked = true;
    }
    const [attackScore] = aggression(norm);
    if (weak.length && attackScore >= W.aggression_gate) {
      harassment += W.dogwhistle_aggressive;
      locked = true;
    }
    const harassmentCats = values.filter((v) => v.entry.t !== "opinion").length;
    if (harassmentCats >= 2) harassment += W.multi_category * (harassmentCats - 1);

    const score = Math.round((harassment + opinion) * 100) / 100;
    const ordered = LEX_LABELS.filter((name) => labels.includes(name)).concat(
      labels.filter((name) => !LEX_LABELS.includes(name))
    );

    const bestLex = Math.max(0, ...values.filter((v) => v.entry.t !== "opinion").map((v) => v.entry.w));
    let suggested = "ignore";
    if (harassment >= 6.0) suggested = "block";
    else if (score >= 2.0) suggested = "review";
    if (locked && suggested === "ignore") suggested = "review";

    // 被判成有问题的那条，连带把弱黑话（跨区/跨出）也打掉
    const flagged = suggested !== "ignore";
    const masked = maskText(text, flagged ? MASK_MIN_WEIGHT_FLAGGED : MASK_MIN_WEIGHT);

    return {
      score,
      suggested,
      labels: ordered,
      locked,
      level: bestLex >= 4.5 ? "高" : bestLex >= 3.0 ? "中" : "低",
      masked,
      maskFloor: flagged ? MASK_MIN_WEIGHT_FLAGGED : MASK_MIN_WEIGHT,
      source: "local",
    };
  }

  // —— 打码（照搬 mask.py：保留首字符，其余变 *）——
  // 弱黑话（跨区/跨出，权重 1.x）平时不打码，免得把「跨出舒适区」打成星号；
  // 但只要这条被判成有问题（分数 ≥ 2），就连带打掉——用户明确要求「跨出也屏蔽」。
  const MASK_MIN_WEIGHT = 2.0;
  const MASK_MIN_WEIGHT_FLAGGED = 1.0;

  // 链接不脱敏：URL 里的字母组合不该被打成星号
  const URL_RE =
    /(?:https?:\/\/|www\.)[^\s<>"'）)】\]]+|[\w.-]+\.(?:com|io|org|net|co|me|app|dev|xyz|top|cc|tv|info|link|page|site|cn|gg|so|to|fun|live|pro)(?:\/[^\s<>"'）)】\]]*)?/gi;

  function urlSpans(text) {
    const out = [];
    URL_RE.lastIndex = 0;
    let m;
    while ((m = URL_RE.exec(text)) !== null) {
      if (!m[0].length) {
        URL_RE.lastIndex += 1;
        continue;
      }
      out.push([m.index, m.index + m[0].length]);
    }
    return out;
  }

  function overlaps(ranges, spans) {
    return ranges.some(([start, end]) => spans.some(([s, e]) => start < e && end > s));
  }

  function maskText(text, minWeight) {
    if (!text) return text;
    const floor = typeof minWeight === "number" ? minWeight : MASK_MIN_WEIGHT;
    const found = [];
    for (const entry of LEXICON) {
      // m=1 的词（比如「男的」）不论权重都打码：权重只管打分
      if (!entry.p || (entry.w < floor && !entry.m)) continue;
      const sources = [];
      if (entry.k === "substring") {
        sources.push(escRe(entry.p));
        const loose = looseSource(entry.p);
        if (loose) sources.push(loose);
      } else if (entry.k === "word") {
        sources.push(`(?<![0-9a-z])${escRe(entry.p)}(?![0-9a-z])`);
      } else {
        sources.push(entry.p);
      }
      for (const source of sources) {
        let rx;
        try {
          rx = new RegExp(source, "gi");
        } catch (e) {
          continue;
        }
        let m;
        while ((m = rx.exec(text)) !== null) {
          if (!m[0].length) {
            rx.lastIndex += 1;
            continue;
          }
          // 第三个值 = 硬打码（来自 mask 词条，比如「男的」）：整个打掉不留头字
          found.push([m.index, m.index + m[0].length, !!entry.m]);
        }
      }
    }
    if (!found.length) return text;
    // 链接整段跳过：URL 里不该出现星号
    const urls = urlSpans(text);
    const usable = urls.length
      ? found.filter((range) => !overlaps([range], urls))
      : found;
    if (!usable.length) return text;
    usable.sort((a, b) => a[0] - b[0]);
    const merged = [];
    for (const [start, end, hard] of usable) {
      const last = merged[merged.length - 1];
      if (last && start <= last[1]) {
        last[1] = Math.max(last[1], end);
        last[2] = last[2] || hard;
      } else {
        merged.push([start, end, hard]);
      }
    }
    let out = "";
    let cursor = 0;
    for (const [start, end, hard] of merged) {
      const piece = text.slice(start, end);
      const keep = hard ? 0 : piece.length <= 5 ? 1 : 2;
      out += text.slice(cursor, start) + piece.slice(0, keep) + "*".repeat(piece.length - keep);
      cursor = end;
    }
    return out + text.slice(cursor);
  }

  // 调试用：控制台里 `__maggotScore('跨畜 就是该 阉了')` 可以直接看判定结果
  window.__maggotScore = function (text) {
    return scoreText(text);
  };

  // 调试用：`__maggotDebug()` 看这一轮到底卡在哪一步
  window.__maggotDebug = function () {
    const list = collectUnits();
    return {
      platform: PLATFORM,
      auto: !!auto,
      hidden: !!document.hidden,
      portVerified: !!portVerified,
      error: lastError || "",
      cards: list.length,
      seen: seen.size,
      cached: scoreCache.size,
      shield: { on: shieldOn, mode: shieldMode, hidden: shieldStats.hidden, safe: shieldStats.safe },
      rows: list.slice(0, 500).map((c) => {
        const t = textOf(c);
        let score = null;
        let err = "";
        try {
          score = t ? scoreText(t).score : null;
        } catch (e) {
          err = String((e && e.message) || e);
        }
        const m = mountPoint(c);
        return {
          text: t.slice(0, 36),
          len: t.length,
          mount: m ? (m.parent.nodeType === 11 ? "#shadow" : m.parent.tagName || "?") : "NONE",
          drawn: !!(c.__maggotBadge && c.__maggotBadge.isConnected),
          done: c.dataset.maggotDone || "",
          avatar: PLATFORM === "bilibili" ? biliAvatar(c) : avatarOf(c),
          url: statusOf(c).url,
          del: PLATFORM === "bilibili" ? canDelete(c) : false,
          score,
          err,
        };
      }),
    };
  };

  // 调试/回归用：拿到某张卡片会发给 AI 的上下文（攻击按钮走的同一个函数）
  window.__maggotThreadContext = function (index) {
    const list = collectUnits();
    const unit = list[index] || null;
    if (!unit) return "";
    return formatContext(collectThreadContext(unit));
  };

  function queueScore(unit, key, text) {
    if (!key || !text) return;
    let r = scoreCache.get(key);
    if (!r) {
      try {
        r = scoreText(text);
      } catch (e) {
        return;
      }
      scoreCache.set(key, r);
    }
    decorate(unit, r);
  }

  // ———————— 上报 ————————
  async function flush() {
    if (busy) return 0;
    const batch = unsent();
    if (!batch.length) return 0;
    busy = true;
    try {
      // 分批发送，单批不超过 100 条，防止请求体过大
      const toSend = batch.slice(0, 100);
      const payload = {
        items: toSend,
        me: myHandle(),
        me_profile: myProfile(),
        page: location.href,
        // 软件要能看出「页面上跑的到底是哪一版扩展」——
        // 改了采集逻辑但用户没点 ↻ 重载时，这个字段一眼就能说明问题
        script_version: SCRIPT_VERSION,
        platform: PLATFORM,
      };
      
      // 验证数据完整性
      const json = JSON.stringify(payload);
      if (!Array.isArray(payload.items) || payload.items.length !== toSend.length) {
        throw new Error('数据序列化失败：items 数组损坏');
      }
      if (json.length > 2097152) { // 2MB 限制
        throw new Error(`请求体过大 ${json.length} 字节，尝试分批`);
      }
      
      const res = await bridge('/api/ingest', {
        method: 'POST',
        data: json,
      });
      if (res.status !== 200 || !res.data || !res.data.ok) {
        throw new Error(`HTTP ${res.status} ${(res.data && res.data.message) || ''}`);
      }
      toSend.forEach((it) => sent.add(it.id));
      uploaded += toSend.length;
      lastOkAt = Date.now();
      lastError = '';
      // 软件说还没登录 → 顺手把 cookie 推过去（只试一次，失败就退回手动）
      if (res.data && res.data.needs_cookies && !loginPushed) {
        loginPushed = true;
        pushLogin(true);
      }
      return toSend.length;
    } catch (err) {
      lastError = err.message || String(err);
      portVerified = false; // 下次先重新探端口（软件可能重启换了端口）
      throw err;
    } finally {
      busy = false;
      updatePanel();
    }
  }

  // ———————— 自动扫描 ————————
  // 哪些页面干活：默认全站都干，只排除没必要的地方。
  // 以前是「白名单只有通知/时间线/推文页」，结果在用户主页、搜索页、列表页
  // 全都没有胶囊 —— 看着就像「扩展坏了」。
  const SKIP_PATHS = [/^\/messages/, /^\/settings/, /^\/i\//, /^\/compose/, /^\/login/, /^\/signup/];
  function autoEligible() {
    if (PLATFORM === "bilibili") {
      // 视频页 / 番剧页才有评论区
      return /\/(video|bangumi|read|opus|dynamic)\b/.test(location.pathname) || true;
    }
    return !SKIP_PATHS.some((re) => re.test(location.pathname));
  }

  let mutTimer = null;
  let flushing = false;

  // 扫描：纯本地、同步、很快。发送：网络，可能很慢。两者必须解耦，
  // 否则一个卡住的请求就能让整轮抓取停摆，滚过去的通知就再也抓不到了。
  function scanNow() {
    const added = scanOnce();
    if (added) updatePanel();
    return added;
  }

  async function flushNow() {
    if (flushing) return;
    flushing = true;
    try {
      if (!portVerified) await discover();
      if (unsent().length) await flush();
    } catch (e) {
      /* 软件没开就留着，下一轮再说 */
    } finally {
      flushing = false;
      updatePanel();
    }
  }

  let diagAt = 0;
  let errAt = 0;

  // 页面上有卡片却一个胶囊都没画出来时，把每条卡片的关键信息打出来，
  // 用户复制这一行就能定位（比截图快得多）
  function diagnose() {
    if (PLATFORM === "bilibili") {
      const all = collectUnits();
      const rows = all.slice(0, 4).map((card) => {
        const t = textOf(card);
        let score = "n/a";
        let err = "";
        if (t) {
          try {
            score = scoreText(t).score;
          } catch (e) {
            err = String((e && e.message) || e);
          }
        }
        return {
          tag: (card.tagName || "").toLowerCase() + (card.id ? "#" + card.id : ""),
          textLen: t.length,
          name: !!biliNameEl(card),
          id: biliId(card) || "(无)",
          // main.js 在主世界抄下来的属性有没有到
          stamp: biliAttr(card, "rpid") || "(无)",
          body: (biliBodyEl(card) || {}).tagName || "(无)",
          mount: !!mountPoint(card),
          // 胶囊现在挂在 shadow 里，必须穿透着查
          badge: !!deepQuery(card.shadowRoot || card, ".maggot-badge"),
          score,
          err,
        };
      });
      console.warn(
        "[maggot] B站诊断：" +
          JSON.stringify({ path: location.pathname, cards: all.length, samples: rows })
      );
      return;
    }
    const counts = {
      path: location.pathname,
      article: document.querySelectorAll("article").length,
      roleArticle: document.querySelectorAll('[role="article"]').length,
      cell: document.querySelectorAll('[data-testid="cellInnerDiv"]').length,
      texts: document.querySelectorAll(TEXT_SEL).length,
      names: document.querySelectorAll('[data-testid="User-Name"]').length,
    };
    // 第一条正文节点的祖先链 —— X 换成什么容器，这一串一看就知道
    const chain = [];
    let el = document.querySelector(TEXT_SEL);
    while (el && chain.length < 8) {
      let tag = el.tagName ? el.tagName.toLowerCase() : "?";
      const tid = el.getAttribute && el.getAttribute("data-testid");
      const role = el.getAttribute && el.getAttribute("role");
      if (tid) tag += `[${tid}]`;
      if (role) tag += `[role=${role}]`;
      chain.push(tag);
      el = el.parentElement;
    }
    const units = collectUnits()
      .filter((unit) => unit.querySelectorAll(TEXT_SEL).length)
      .slice(0, 3)
      .map((unit) => {
        const text = textOf(unit).trim();
        let score = "n/a";
        let err = "";
        if (text) {
          try {
            score = scoreText(text).score;
          } catch (e) {
            err = String((e && e.message) || e);
          }
        }
        return {
          tag: unit.tagName.toLowerCase() + (unit.dataset.maggotUnit ? "(quote)" : ""),
          textLen: text.length,
          name: !!unit.querySelector('[data-testid="User-Name"]'),
          mount: !!mountPoint(unit),
          score,
          err,
        };
      });
    console.warn("[maggot] 诊断：" + JSON.stringify({ counts, chain, units }));
  }

  function tick() {
    // 注意：auto 只管「要不要往软件送」，不能管「要不要标记」。
    // 以前 auto=false 就直接 return，结果关掉自动同步 = 连胶囊都没了。
    if (!autoEligible()) return;
    try {
      scanNow();
    } catch (e) {
      // 一张卡出错不该拖垮整轮
      if (Date.now() - errAt > 30000) {
        errAt = Date.now();
        console.error("[maggot] 扫描出错：", e);
      }
    }
    if (auto) flushNow();
    // 诊断：页面上有卡片但一个胶囊都没有 —— 说明 DOM 结构和预期不一样，
    // 在控制台打一次，方便把原因发出来（每 30 秒最多一次）
    const now = Date.now();
    if (now - diagAt > 30000) {
      const cards = collectUnits().length;
      // B 站的胶囊画在 shadow DOM 里，querySelectorAll 查不到 —— 会一直误报「没有胶囊」
      const badges =
        PLATFORM === "bilibili"
          ? deepQueryAll(document.body, ".maggot-badge").length
          : document.querySelectorAll(".maggot-badge").length;
      if (cards > 0 && badges === 0) {
        diagAt = now;
        console.warn(`[maggot] 找到 ${cards} 条卡片但没有画出任何胶囊。`);
        diagnose();
      }
    }
  }

  function scheduleScan() {
    clearTimeout(mutTimer);
    mutTimer = setTimeout(tick, 700);
  }

  // ———————— 面板 ————————
  let statusEl = null;
  let autoBox = null;
  let noticeTimer = null;
  let panelEl = null;
  let bodyEl = null;
  let miniEl = null;
  let minBtnEl = null;
  let titleEl = null;
  let dragState = null;

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) =>
      ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])
    );
  }

  function setNotice(msg, ms) {
    notice = msg;
    updatePanel();
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => {
      notice = '';
      updatePanel();
    }, ms || 4000);
  }

  function updatePanel() {
    if (!statusEl) return;
    const pending = unsent().length;
    let state;
    if (lastError) state = '<span style="color:#ff8f92">✕ 未连接</span>';
    else if (authOk === false) state = '<span style="color:#ffc466">● 连上了，口令不对</span>';
    else if (lastOkAt) state = '<span style="color:#9fe8b0">● 已连接</span>';
    else state = '<span style="opacity:.6">… 探测端口</span>';

    const scope = auto ? (autoEligible() ? '本页自动标记中' : '本页不处理（消息/设置页）')
                       : '自动同步已关';

    const shieldLine = shieldOn
      ? `<br><span style="color:#ffc466">🛡 防网暴</span> ` +
        `<span style="opacity:.7">${shieldMode === 'local' ? '本地' : shieldMode === 'ai' ? 'AI' : '双模式'}` +
        ` · 遮住 <b>${shieldStats.hidden}</b> · 放开 <b>${shieldStats.safe}</b>` +
        (shieldActive ? ` · 打分中 ${shieldActive}` : '') +
        `</span>`
      : '';

    statusEl.innerHTML =
      `${state} <span style="opacity:.45">:${port}</span>` +
      `<br>采到 <b>${seen.size}</b> · 送走 <b>${uploaded}</b>` +
      (pending ? ` · 待送 <b style="color:#ffc466">${pending}</b>` : '') +
      (badged ? ` · 标记 <b>${badged}</b>` : '') +
      `<br><span style="opacity:.5">${scope}</span>` +
      shieldLine +
      (lastError ? `<br><span style="color:#ff8f92">${esc(lastError)}</span>` : '') +
      (notice ? `<br><span style="color:#9fe8b0">${esc(notice)}</span>` : '');

    if (miniEl) {
      const dot = lastError ? '✕' : lastOkAt ? '●' : '…';
      miniEl.textContent = `${dot} ${seen.size}`;
      miniEl.style.color = lastError ? '#ff8f92' : lastOkAt ? '#9fe8b0' : '#c9d1d9';
    }
    if (autoBox) autoBox.checked = auto;
  }

  // 一键发送：扫一次 + 探端口 + 发送，并把结果写回面板
  async function sendNow() {
    if (busy) {
      setNotice('正在发送…');
      return;
    }
    try {
      if (!portVerified) await discover();
      scanNow();
      const count = await flush();
      if (count) setNotice(`已发送 ${count} 条到软件`);
      else setNotice('没有新内容（都发过了）');
    } catch (e) {
      setNotice(`发送失败：${e.message || e}（软件开着吗？）`, 6000);
    }
    updatePanel();
  }

  function button(label, onClick, style) {
    const b = document.createElement('button');
    b.textContent = label;
    Object.assign(b.style, {
      display: 'block',
      width: '100%',
      margin: '4px 0',
      padding: '6px 8px',
      borderRadius: '6px',
      border: '1px solid rgba(255,255,255,.18)',
      background: 'rgba(255,255,255,.08)',
      color: '#e7e9ea',
      fontSize: '12px',
      cursor: 'pointer',
    });
    if (style) Object.assign(b.style, style);
    b.addEventListener('click', onClick);
    return b;
  }

  function askSettings() {
    const p = prompt('本地软件端口（界面启动时会打印）', String(port));
    if (p === null) return;
    const next = parseInt(p, 10);
    if (next > 0 && next < 65536) {
      port = next;
      cfgSet('port', port);
    }
    const t = prompt('接入口令（config.toml 的 [bridge] token）', token);
    if (t !== null && t.trim()) {
      token = t.trim();
      cfgSet('token', token);
    }
    lastOkAt = 0;
    lastError = '';
    portVerified = false;
    updatePanel();
    scanNow();
    flushNow();
  }

  // —— 位置与收起 ——
  function viewport() {
    return {
      w: window.innerWidth || document.documentElement.clientWidth || 1400,
      h: window.innerHeight || document.documentElement.clientHeight || 900,
    };
  }

  // 回默认：右下角
  function resetPos() {
    pos = null;
    cfgSet('pos', null);
    if (!panelEl) return;
    panelEl.style.left = '';
    panelEl.style.top = '';
    panelEl.style.right = '16px';
    panelEl.style.bottom = '16px';
  }

  // 不管之前怎么摆的，把它拽回可见范围。彻底不可见就回默认位置。
  function ensureVisible() {
    if (!panelEl) return;
    const rect = panelEl.getBoundingClientRect();
    const { w: vw, h: vh } = viewport();
    if (!rect.width || !rect.height) return;

    const offscreen =
      rect.right < 8 || rect.bottom < 8 || rect.left > vw - 8 || rect.top > vh - 8;
    if (offscreen) {
      resetPos();
      setNotice('面板跑出屏幕了，已放回右下角', 3000);
      return;
    }

    let left = rect.left;
    let top = rect.top;
    if (left + rect.width > vw) left = Math.max(0, vw - rect.width - 4);
    if (top + rect.height > vh) top = Math.max(0, vh - rect.height - 4);
    if (left < 0) left = 0;
    if (top < 0) top = 0;
    if (Math.abs(left - rect.left) > 1 || Math.abs(top - rect.top) > 1) {
      panelEl.style.left = left + 'px';
      panelEl.style.top = top + 'px';
      panelEl.style.right = 'auto';
      panelEl.style.bottom = 'auto';
      pos = { x: Math.round(left), y: Math.round(top) };
      cfgSet('pos', pos);
    }
  }

  function applyPos() {
    if (!panelEl || !pos || typeof pos.x !== 'number') return;
    panelEl.style.left = pos.x + 'px';
    panelEl.style.top = pos.y + 'px';
    panelEl.style.right = 'auto';
    panelEl.style.bottom = 'auto';
  }

  function setMinimized(value, save) {
    minimized = !!value;
    if (save) cfgSet('min', minimized);
    if (!panelEl) return;
    bodyEl.style.display = minimized ? 'none' : 'block';
    titleEl.style.display = minimized ? 'none' : 'inline';
    miniEl.style.display = minimized ? 'inline' : 'none';
    panelEl.style.width = minimized ? 'auto' : '214px';
    minBtnEl.textContent = minimized ? '▢' : '—';
    minBtnEl.title = minimized ? '展开' : '收起';
    updatePanel();
    // 收起后尺寸变了，重新确认它还在屏幕里（这就是"最小化后不见了"的解药）
    requestAnimationFrame(() => ensureVisible());
  }

  function startDrag(e) {
    if (!panelEl) return;
    if (e.target.closest('button') || e.target.closest('input')) return;
    const rect = panelEl.getBoundingClientRect();
    dragState = { dx: e.clientX - rect.left, dy: e.clientY - rect.top };
    panelEl.style.left = rect.left + 'px';
    panelEl.style.top = rect.top + 'px';
    panelEl.style.right = 'auto';
    panelEl.style.bottom = 'auto';
    e.preventDefault();
  }

  function onDragMove(e) {
    if (!dragState || !panelEl) return;
    const { w: vw, h: vh } = viewport();
    const w = panelEl.offsetWidth || 214;
    const h = panelEl.offsetHeight || 46;
    // 用面板**真实**宽高钳制，别让它半个身子挂在屏幕外
    const x = Math.min(Math.max(0, e.clientX - dragState.dx), Math.max(0, vw - w));
    const y = Math.min(Math.max(0, e.clientY - dragState.dy), Math.max(0, vh - h));
    panelEl.style.left = x + 'px';
    panelEl.style.top = y + 'px';
  }

  function endDrag() {
    if (!dragState || !panelEl) return;
    dragState = null;
    ensureVisible();
    pos = {
      x: parseInt(panelEl.style.left, 10) || 0,
      y: parseInt(panelEl.style.top, 10) || 0,
    };
    cfgSet('pos', pos);
  }

  document.addEventListener('pointermove', onDragMove);
  document.addEventListener('pointerup', endDrag);
  document.addEventListener('pointercancel', endDrag);
  window.addEventListener('resize', () => ensureVisible());
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) ensureVisible();
  });

  function buildPanel() {
    if (document.getElementById(PANEL_ID)) return;
    const panel = document.createElement('div');
    panel.id = PANEL_ID;
    Object.assign(panel.style, {
      position: 'fixed',
      right: '16px',
      bottom: '16px',
      zIndex: '2147483000',
      width: '214px',
      padding: '10px',
      borderRadius: '10px',
      background: 'rgba(0,0,0,.9)',
      border: '1px solid rgba(255,255,255,.14)',
      color: '#e7e9ea',
      font: '12px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif',
      boxShadow: '0 6px 22px rgba(0,0,0,.45)',
      userSelect: 'none',
    });
    panelEl = panel;

    const header = document.createElement('div');
    Object.assign(header.style, {
      display: 'flex',
      alignItems: 'center',
      gap: '6px',
      cursor: 'move',
      margin: '-2px 0 6px',
      touchAction: 'none',
    });
    header.title = '按住这里可以拖动；双击回到右下角';
    header.addEventListener('pointerdown', startDrag);
    header.addEventListener('dblclick', (e) => {
      e.preventDefault();
      resetPos();
      setNotice('已放回右下角');
    });

    titleEl = document.createElement('span');
    titleEl.innerHTML =
      `蛆虫扫地机 <span style="opacity:.4;font-weight:400">v${SCRIPT_VERSION}</span>`;
    titleEl.style.fontWeight = '600';
    titleEl.style.whiteSpace = 'nowrap';

    miniEl = document.createElement('span');
    miniEl.style.display = 'none';
    miniEl.style.fontWeight = '600';
    miniEl.style.whiteSpace = 'nowrap';

    minBtnEl = document.createElement('button');
    minBtnEl.textContent = '—';
    Object.assign(minBtnEl.style, {
      marginLeft: 'auto',
      padding: '0 7px',
      lineHeight: '18px',
      fontSize: '13px',
      background: 'rgba(255,255,255,.08)',
      border: '1px solid rgba(255,255,255,.18)',
      borderRadius: '6px',
      color: '#e7e9ea',
      cursor: 'pointer',
    });
    minBtnEl.addEventListener('click', (e) => {
      e.stopPropagation();
      setMinimized(!minimized, true);
    });

    header.append(titleEl, miniEl, minBtnEl);

    const body = document.createElement('div');
    bodyEl = body;

    statusEl = document.createElement('div');
    statusEl.style.margin = '4px 0 8px';
    statusEl.style.lineHeight = '1.65';

    const autoRow = document.createElement('label');
    autoRow.style.display = 'flex';
    autoRow.style.alignItems = 'center';
    autoRow.style.gap = '6px';
    autoRow.style.margin = '6px 0';
    autoRow.title = '通知页 / 推文详情页 / with_replies 页，自动把新内容送过去';
    autoBox = document.createElement('input');
    autoBox.type = 'checkbox';
    autoBox.checked = auto;
    autoBox.addEventListener('change', () => {
      auto = autoBox.checked;
      cfgSet('auto', auto);
      updatePanel();
      if (auto) tick();
    });
    const autoLabel = document.createElement('span');
    autoLabel.textContent = '自动同步';
    autoRow.append(autoBox, autoLabel);

    body.append(statusEl);
    body.append(
      button('一键发送到软件', sendNow, {
        background: 'rgba(59,130,246,.32)',
        borderColor: 'rgba(59,130,246,.65)',
        fontWeight: '600',
        padding: '8px',
        margin: '0 0 6px',
      })
    );
    body.append(
      button('扫一屏并发送', async () => {
        scanNow();
        await sendNow();
      })
    );
    body.append(button('同步登录状态到软件', () => pushLogin(false)));
    body.append(autoRow);

    // —— 防网暴模式 ——
    const shieldBox = document.createElement('div');
    shieldBox.style.cssText = 'margin:8px 0;padding:8px;border:1px solid #2b3340;border-radius:8px';
    const shieldRow = document.createElement('label');
    shieldRow.style.cssText = 'display:flex;align-items:center;gap:6px;font-weight:600';
    shieldRow.title = '先把所有内容盖成 ***，再并发打分，只自动放出「安全」的';
    const shieldCheck = document.createElement('input');
    shieldCheck.type = 'checkbox';
    shieldCheck.checked = shieldOn;
    const shieldLabel = document.createElement('span');
    shieldLabel.textContent = '防网暴模式';
    shieldRow.append(shieldCheck, shieldLabel);

    const modeRow = document.createElement('div');
    modeRow.style.cssText = 'display:flex;align-items:center;gap:6px;margin-top:6px;font-size:12px;opacity:.9';
    const modeText = document.createElement('span');
    modeText.textContent = '打分方式';
    const modeSel = document.createElement('select');
    modeSel.style.cssText =
      'flex:1;background:#0f1319;color:#e6e8eb;border:1px solid #2b3340;border-radius:6px;padding:3px 6px';
    [
      ['local', '本地规则（快，不花钱）'],
      ['ai', 'AI 判定（准，费额度）'],
      ['both', '双模式（本地先筛，AI 复核）'],
    ].forEach(([value, label]) => {
      const opt = document.createElement('option');
      opt.value = value;
      opt.textContent = label;
      if (value === shieldMode) opt.selected = true;
      modeSel.appendChild(opt);
    });
    const modeHint = document.createElement('div');
    modeHint.style.cssText = 'margin-top:6px;font-size:11px;opacity:.55;line-height:1.5';
    modeHint.textContent = '开启后所有内容默认显示 ***，判为安全的自动展开，其余点一下展开。';

    modeRow.append(modeText, modeSel);
    shieldBox.append(shieldRow, modeRow, modeHint);
    body.append(shieldBox);

    shieldCheck.addEventListener('change', () => {
      shieldOn = shieldCheck.checked;
      cfgSet('shield', shieldOn);
      applyShieldAll();
      updatePanel();
    });
    modeSel.addEventListener('change', () => {
      shieldMode = modeSel.value;
      cfgSet('shieldMode', shieldMode);
      if (shieldOn) applyShieldAll();
      updatePanel();
    });

    // —— 大模型（可选）：和软件里的配置项一致 ——
    const llmBox = document.createElement('div');
    llmBox.style.margin = '8px 0';
    const llmHead = document.createElement('div');
    llmHead.style.cssText = 'display:flex;align-items:center;gap:6px;font-weight:600;margin-bottom:4px';
    const llmTitle = document.createElement('span');
    llmTitle.textContent = '大模型（AI 判定 / 攻击）';
    const llmState = document.createElement('span');
    llmState.style.cssText = 'font-weight:400;opacity:.6';
    llmHead.append(llmTitle, llmState);

    const mk = (ph, type) => {
      const i = document.createElement('input');
      i.placeholder = ph;
      i.type = type || 'text';
      i.style.cssText =
        'width:100%;box-sizing:border-box;margin:2px 0;padding:4px 6px;border-radius:6px;' +
        'border:1px solid #2b3340;background:#0f1319;color:#e6e8eb;font:12px/1.5 inherit';
      return i;
    };
    const inBase = mk('接口地址，填到 /v1，如 https://api.deepseek.com/v1');
    const inKey = mk('API Key', 'password');
    const inModel = mk('模型名，如 deepseek-flash');
    const modelList = document.createElement('datalist');
    modelList.id = 'maggot-llm-models';
    inModel.setAttribute('list', modelList.id);
    const llmRow = document.createElement('div');
    llmRow.style.cssText = 'display:flex;gap:6px;align-items:center;margin-top:2px';
    const llmToggle = document.createElement('label');
    llmToggle.style.cssText = 'display:flex;align-items:center;gap:4px;font-size:12px;opacity:.85';
    const llmBoxInput = document.createElement('input');
    llmBoxInput.type = 'checkbox';
    const llmToggleText = document.createElement('span');
    llmToggleText.textContent = '启用';
    llmToggle.append(llmBoxInput, llmToggleText);

    // 自动判定：开了以后每张新卡片自动跑一次 AI（同一页限量，避免烧额度）
    const autoAiLabel = document.createElement('label');
    autoAiLabel.style.cssText = 'display:flex;align-items:center;gap:4px;font-size:12px;opacity:.85;margin-top:2px';
    const autoAiBox = document.createElement('input');
    autoAiBox.type = 'checkbox';
    const autoAiText = document.createElement('span');
    autoAiText.textContent = '自动判定新评论（每页最多 15 条）';
    autoAiLabel.append(autoAiBox, autoAiText);

    function fillLlmForm(cfg) {
      const c = cfg || {};
      inBase.value = c.base_url || '';
      inKey.value = c.api_key || '';
      inModel.value = c.model || '';
      llmBoxInput.checked = !!c.enabled;
      autoAiBox.checked = !!c.auto_ai;
      llmState.textContent = llmReady() ? '' : '（未配置）';
    }

    async function saveLlm() {
      const cfg = {
        enabled: llmBoxInput.checked,
        base_url: inBase.value.trim().replace(/\/+$/, ''),
        api_key: inKey.value.trim(),
        model: inModel.value.trim(),
        auto_ai: autoAiBox.checked,
        auto_ai_limit: 15,
      };
      await sendBg({ type: 'maggot-llm-config', config: cfg });
      llmCfg = cfg;
      llmState.textContent = llmReady() ? '' : '（未配置）';
      setNotice('大模型配置已保存');
      if (cfg.enabled && cfg.auto_ai) {
        autoAiLeft = 0;
        scanNow();
      }
    }

    const btnRow = document.createElement('div');
    btnRow.style.cssText = 'display:flex;gap:6px;margin-top:4px';
    const getModels = button('获取模型', async () => {
      getModels.textContent = '…';
      const res = await sendBg({
        type: 'maggot-llm',
        action: 'models',
        base: inBase.value.trim(),
        api_key: inKey.value.trim() || undefined,
      });
      getModels.textContent = '获取模型';
      if (!res || !res.ok) {
        setNotice('取模型失败：' + ((res && res.message) || '未知'), 7000);
        return;
      }
      modelList.innerHTML = '';
      (res.models || []).forEach((m) => {
        const o = document.createElement('option');
        o.value = m;
        modelList.appendChild(o);
      });
      if (!inModel.value && res.models && res.models.length) inModel.value = res.models[0];
      setNotice(`取到 ${res.models.length} 个模型，下拉里选`);
    });
    const saveBtn = button('保存', saveLlm);
    btnRow.append(getModels, saveBtn);

    llmBox.append(llmHead, inBase, inKey, inModel, modelList, llmToggle, autoAiLabel, btnRow);
    body.append(llmBox);
    loadLlmCfg().then((cfg) => {
      fillLlmForm(cfg);
      if (llmReady() && cfg && cfg.auto_ai) {
        autoAiLeft = 0;
        scanNow();
      }
    });

    body.append(button('设置端口 / 口令', askSettings));
    body.append(button('复制全部（备用）', copyAll));
    body.append(button('清空本地缓存', clearAll, { color: '#f4212e' }));

    const hint = document.createElement('div');
    hint.textContent = '只读页面 · 不发写请求 · 顶部可拖动';
    hint.style.opacity = '.45';
    hint.style.marginTop = '6px';
    body.append(hint);

    panel.append(header, body);
    document.body.appendChild(panel);
    applyPos();
    setMinimized(minimized, false);
    updatePanel();
  }

  function clearAll() {
    seen.clear();
    sent.clear();
    persist();
    setNotice('已清空本地缓存');
  }

  async function copyAll() {
    const items = Array.from(seen.values());
    const text = JSON.stringify({ source: 'extension', count: items.length, items }, null, 2);
    try {
      if (typeof GM_setClipboard === 'function') GM_setClipboard(text, 'text');
      else await navigator.clipboard.writeText(text);
      setNotice(`已复制 ${items.length} 条到剪贴板（可去界面「粘贴导入」）`, 5000);
    } catch (e) {
      setNotice('复制失败', 4000);
    }
  }

  // ———————— 举报助手 ———————
  // 从软件点「举报」会打开 <推文>#maggot-report。这里自动把 ⋯ → 举报 点开，
  // **选原因和提交留给你自己点**：既不会误报到错的推文/错的原因，
  // 也不会变成"自动举报"（那是平台明确禁止的行为）。
  const REPORT_HASH = "#maggot-report";

  function sleep(ms) {
    return new Promise((r) => setTimeout(r, ms));
  }

  async function waitFor(fn, seconds) {
    const until = Date.now() + seconds * 1000;
    while (Date.now() < until) {
      try {
        const hit = fn();
        if (hit) return hit;
      } catch (e) {
        /* DOM 还没就绪，继续等 */
      }
      await sleep(200);
    }
    return null;
  }

  function articleById(id) {
    for (const a of document.querySelectorAll('a[href*="/status/"]')) {
      const href = a.getAttribute("href") || "";
      if (href.includes("/status/" + id)) {
        const art = a.closest("article");
        if (art) return art;
      }
    }
    return document.querySelector('article[data-testid="tweet"]');
  }

  async function reportFlow() {
    const m = location.pathname.match(/\/status\/(\d+)/);
    if (!m) {
      setNotice("这条链接里没有推文 ID，没法自动打开举报", 7000);
      return;
    }
    const art = articleById(m[1]);
    if (!art) {
      setNotice("没找到这条推文，先往下翻一点再点举报", 8000);
      return;
    }
    art.scrollIntoView({ block: "center" });
    art.style.outline = "2px solid #ffd066";
    art.style.outlineOffset = "2px";
    await sleep(500);
    const caret = art.querySelector('[data-testid="caret"]');
    if (!caret) {
      setNotice("没找到 ⋯ 按钮，你手动点一下", 8000);
      return;
    }
    caret.click();
    const item = await waitFor(
      () =>
        Array.from(document.querySelectorAll('[role="menuitem"]')).find((el) =>
          /举报|Report/i.test(el.textContent || "")
        ),
      8
    );
    if (!item) {
      setNotice("菜单没弹出来，你手动点 ⋯ → 举报", 8000);
      return;
    }
    item.click();
    setNotice("举报面板已打开 —— 选个原因，然后自己点提交", 10000);
  }

  function maybeReportHash() {
    if (location.hash !== REPORT_HASH) return;
    // 用完立刻清掉 hash，免得刷新时又触发一次
    try {
      history.replaceState(null, "", location.pathname + location.search);
    } catch (e) {
      /* 某些环境不让改，忽略 */
    }
    setTimeout(() => {
      reportFlow();
    }, 1200);
  }

  // ———————— 启动 ————————
  loadStored();
  const boot = async () => {
    buildPanel();
    if (PLATFORM === "bilibili") askMyBiliMid(); // 知道我是谁，才能决定「删除」按钮出不出来
    await discover(); // 先探端口，面板一秒内就能显示连没连上
    updatePanel();
    scanNow();
    flushNow();
    maybeReportHash();
  };
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  // 切回这个标签页时立刻同步一次（离开期间新通知可能已经进来了）
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) tick();
  });

  // X 是 SPA：切页后 DOM 换掉，面板可能被顶掉
  setInterval(() => {
    if (!document.getElementById(PANEL_ID) && document.body) buildPanel();
    updatePanel();
  }, 1000);

  // 页面里改了 hash（比如从别处点链接跳过来）也认
  window.addEventListener("hashchange", maybeReportHash);

  // 只看页面内容的变化；自己面板的刷新不要触发扫描（否则 1 秒一次自激）
  function startObserver() {
    if (!document.documentElement) return;
    new MutationObserver((records) => {
      const panel = document.getElementById(PANEL_ID);
      if (panel && records.every((r) => panel.contains(r.target))) return;
      scheduleScan();
    }).observe(document.documentElement, { childList: true, subtree: true });

    // 兜底轮询：有些新通知不触发 mutation（或者被虚拟列表复用节点）
    // ★ 这条不能受 auto 管：auto 只是「要不要往软件送」，关掉自动同步也必须继续标记。
    //   以前写的是 `if (auto && !document.hidden)`，于是关掉自动同步后
    //   只有 DOM 变动才会补标记 —— 测的时候就表现为「卡片出来了、一个胶囊都没有」。
    setInterval(() => {
      if (!document.hidden) tick();
    }, 5000);
  }

  // 脚本可能比 DOM 先到（document-start / CDP 注入），那种情况等文档就绪再挂
  if (document.documentElement) {
    startObserver();
  } else {
    document.addEventListener('DOMContentLoaded', startObserver, { once: true });
  }

  if (typeof GM_registerMenuCommand === 'function') {
    GM_registerMenuCommand('一键发送到软件', sendNow);
    GM_registerMenuCommand('设置端口 / 口令', askSettings);
    GM_registerMenuCommand('面板回到右下角', () => {
      resetPos();
      setMinimized(false, true);
      setNotice('已放回右下角');
    });
  }
})();

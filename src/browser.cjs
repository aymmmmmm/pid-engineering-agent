const assert = require('node:assert/strict');
const {chromium}=require('playwright');
const {pathToFileURL}=require('url');
(async()=>{
 const browser=await chromium.launch({args:['--no-sandbox']});
 try {
  const p=await browser.newPage({viewport:{width:1360,height:950}});
  const errors=[];
  p.on('pageerror',e=>errors.push(String(e)));
  await p.goto(pathToFileURL(process.argv[2]).href);
  let count=0;
  for (const k of await p.evaluate(()=>Object.keys(data))) {
    await p.selectOption('#case',k);
    const notice=await p.textContent('#notice');
    assert(notice.includes('整页待核'));
    const link=await p.locator('#graph').evaluate(a=>a.href);
    const file=JSON.parse(require('node:fs').readFileSync(new URL(link),'utf8'));
    assert.equal(file.acceptance.sheet,'待核');
    if(k==='P501历史'){
      assert.equal(file.acceptance.missingObjects.instrument.length,21);
      assert(notice.includes('21 个仪表')&&notice.includes('“通过”'));
    }
    await p.click('#first');await p.click('#next');await p.click('#prev');
    count+=await p.evaluate(async()=>{
      for (let j=0;j<rows.length;j++) {
         draw(j);await el('pic').decode();
         if(!el('answer').textContent||!el('prompt').textContent)throw Error('缺少调用记录');
      }
      return rows.length;
    });
    if(k==='P501历史')await p.screenshot({path:process.argv[3]});
  }
  assert.equal(count,138);
  await p.setViewportSize({width:390,height:844});
  assert(await p.evaluate(()=>document.documentElement.scrollWidth<=390));
  assert.deepEqual(errors,[]);
  console.log('四份副本及待核状态，138 个视图、实际输入及响应均可打开，切换正常，窄屏无页面横向溢出。');
 } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});

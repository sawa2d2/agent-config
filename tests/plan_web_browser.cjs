'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {createInterface} = require('node:readline');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
(async () => {
  const workspace = fs.mkdtempSync(path.join(os.tmpdir(), 'action-browser-'));
  const server = spawn(path.resolve(__dirname, '../bin/agent-task'), ['plan-web', '--workspace', workspace, '--host', '127.0.0.1', '--port', '0']);
  let browser;
  try {
    let url, token;
    await new Promise((resolve, reject) => {
      const timeout = setTimeout(() => reject(new Error('Server startup timeout')), 10000);
      server.once('exit', code => reject(new Error(`Server exited: ${code}`)));
      const lines = createInterface({input: server.stdout});
      lines.on('line', line => {
        if (line.startsWith('Plan Web: ')) url = line.slice(10);
        if (line.startsWith('Owner token: ')) token = line.slice(13);
        if (url && token) {clearTimeout(timeout); resolve();}
      });
    });
    browser = await chromium.launch({headless: true});
    for (const width of [390, 1280]) {
      const page = await browser.newPage({viewport: {width, height: 820}});
      await page.goto(url);
      await page.getByLabel('Owner token').fill('wrong');
      await page.getByRole('button', {name:'Connect', exact:true}).click();
      await page.getByRole('status').filter({hasText:'Owner token required'}).waitFor();
      await page.getByLabel('Owner token').fill(token);
      await page.getByRole('button', {name:'Connect', exact:true}).click();
      await page.getByText('No action required.', {exact:true}).waitFor();
      let revision='r1', writes=[], deferred=false, failure='stale', release, custom=true;
      const items=()=> ['decision','verification','manual','merge','permission'].map(category=> ({
        id:category, revision, category, title:category, owner:'Planner', request:'Review <script>literal</script>',
        ...(category==='decision'?{accepts_custom:custom}:{}),
        candidates:category==='decision'?['CSV']:[],
        ...(category==='merge'?{reply:{content:'A "/exact/worktree"'}}:{}),
        ...(category==='verification'&&deferred?{delivery:'sent',response:'I will do it now'}:{})
      }));
      await page.route('**/api', async route => {
        const body=route.request().postDataJSON();
        if(body.op==='list') return route.fulfill({json:{items:items()}});
        writes.push(body);
        await new Promise(resolve=> {release=resolve;});
        if(!failure && body.choice==='verify-defer') deferred=true;
        return route.fulfill({status:failure?409:200,json:failure?{code:failure,error:'Refresh before retrying'}:{ok:true}});
      });
      const refresh=async()=> {
        await page.getByRole('button',{name:'Refresh',exact:true}).click();
        await page.getByRole('status').filter({hasText:'5 requests'}).waitFor();
      };
      const select=category=>page.getByRole('button',{name:`${category} · ${category} · Planner`,exact:true}).click();
      const finish=async()=> {
        for(let i=0;!release&&i<200;i++) await new Promise(r=>setTimeout(r,10));
        assert(release); const done=release; release=null; done();
        await page.getByText('Refresh and review the current request before replying again.',{exact:true}).waitFor();
      };
      await refresh();
      await page.getByLabel('Search requests').fill('decision');
      assert.equal(await page.locator('nav button').count(),1);
      await select('decision');
      await page.getByLabel('Search requests').fill('');
      await page.getByLabel('Answer',{exact:true}).fill('private draft');
      await refresh();
      assert.equal(await page.getByLabel('Answer',{exact:true}).inputValue(),'private draft');
      assert(!JSON.stringify(await page.evaluate(()=>({...sessionStorage}))).includes('private draft'));
      await page.getByRole('button',{name:'Send answer',exact:true}).evaluate(el=>{el.click();el.click();});
      await finish(); assert.equal(writes.length,1);
      await page.getByRole('status').filter({hasText:'stale'}).waitFor();
      revision='r2'; await refresh();
      assert.equal(await page.getByLabel('Answer',{exact:true}).inputValue(),'private draft');
      await page.getByRole('button',{name:'Cancel',exact:true}).click(); assert.equal(writes.length,1);
      await select('decision'); failure=null;
      await page.getByRole('button',{name:'Send answer',exact:true}).click(); await finish(); await refresh();
      assert.equal(await page.getByLabel('Answer',{exact:true}).inputValue(),'');
      custom=false; await refresh();
      assert.equal(await page.locator('#detail textarea').count(),0);
      assert.equal(await page.getByRole('button',{name:'Send answer',exact:true}).count(),0);
      await page.getByRole('button',{name:'CSV',exact:true}).click(); await finish();
      assert.equal(writes.at(-1).answer,'CSV');
      custom=true; await refresh();
      await select('permission');
      await page.getByText('No registered approval; send unavailable.',{exact:true}).waitFor();
      assert.equal(await page.getByRole('button',{name:'Send registered approval',exact:true}).count(),0);
      await select('merge');
      assert.equal(await page.locator('pre').textContent(),'A "/exact/worktree"');
      assert.equal(await page.locator('#detail textarea').count(),0);
      await page.getByRole('button',{name:'Send registered approval',exact:true}).click(); await finish();
      assert.deepEqual(writes.at(-1),{op:'submit',id:'merge',revision:'r2',choice:'registered',answer:''});
      await refresh(); await select('verification');
      await page.getByRole('button',{name:'Defer',exact:true}).click(); await finish();
      await page.getByRole('status').filter({hasText:'remains actionable'}).waitFor();
      await refresh(); assert.equal(await page.getByRole('button',{name:'Worked',exact:true}).isEnabled(),true);
      await page.getByRole('button',{name:'Worked',exact:true}).click(); await finish();
      await refresh(); await page.getByLabel('Answer',{exact:true}).fill('missing export');
      await page.getByRole('button',{name:'Failed',exact:true}).click(); await finish();
      assert.equal(writes.at(-1).choice,'verify-failed');
      assert.equal(writes.at(-1).answer,'missing export');
      await refresh(); await select('manual');
      await page.getByLabel('Answer',{exact:true}).fill('already handled');
      await page.getByRole('button',{name:'No longer needed',exact:true}).click(); await finish();
      assert.equal(writes.at(-1).choice,'manual-unneeded');
      assert.equal(writes.at(-1).answer,'already handled');
      for(const code of ['pending','unavailable']) {
        failure=code; await refresh(); await select('decision');
        await page.getByRole('button',{name:'CSV',exact:true}).click(); await finish();
        await page.getByRole('status').filter({hasText:code}).waitFor();
      }
      let submissions = [];
      await page.unroute('**/api');
      await page.route('**/api', route => {
        const body = route.request().postDataJSON();
        if (body.op === 'list') return route.fulfill({json:{items:[],task_requests:true}});
        if (body.op === 'sections') return route.fulfill({json:{sections:[{key:'one',title:'One'},{key:'two',title:'Two'}]}});
        submissions.push(body);
        return submissions.length === 1 ? route.fulfill({status:503,json:{error:'Saved task; retry'}})
          : route.fulfill({json:{id:'saved-id',status:'Queued for Planner'}});
      });
      await page.getByRole('button',{name:'Refresh',exact:true}).click();
      await page.getByLabel('Plan section').selectOption('two');
      await page.getByLabel('Request text').fill('First line\n日本語');
      await page.getByRole('button',{name:'Submit task'}).click();
      await page.getByRole('button',{name:'Retry task'}).click();
      await page.getByText('Queued for Planner · saved-id').waitFor();
      assert.deepEqual(submissions[0],submissions[1]);
      assert.equal(submissions[0].section,'two');
      assert.equal(submissions[0].text,'First line\n日本語');
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
      await page.close();
    }
    console.log('PASS authenticated standalone HTTP browser: 390px and 1280px; search, drafts, categories, stale/duplicate/pending/unavailable');
  } finally {
    if(browser) await browser.close();
    server.kill(); await new Promise(resolve=>server.exitCode!==null?resolve():server.once('exit',resolve));
    fs.rmSync(workspace,{recursive:true,force:true});
  }
})().catch(error=>{console.error(error);process.exitCode=1;});

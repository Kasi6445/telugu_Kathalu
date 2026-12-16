const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const path = require('path');
const root = path.resolve(__dirname, '..');
const context = {window:{location:{origin:'https://www.telugukathalu.in'}},URL};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(root,'static/security.js'),'utf8'),context);
const security = context.window.StorySecurity;
assert.strictEqual(security.html('<img src=x onerror="bad()">'), '&lt;img src=x onerror=&quot;bad()&quot;&gt;');
for(const url of ['javascript:alert(1)','https://evil.example/x','https://www.telugukathalu.in@evil.example/x','data:text/html,x']) assert.strictEqual(security.media(url),'/static/icon-512.png');
assert.strictEqual(security.media('/static/icon-512.png'),'https://www.telugukathalu.in/static/icon-512.png');
assert.strictEqual(security.storyPath('../private'),'/');
assert.strictEqual(security.storyPath('good-story'),'/story/good-story/');
for (const name of ['index.html','story.html','favorites.html']) {
 const html=fs.readFileSync(path.join(root,name),'utf8');
 for(const match of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/g)){
  if(/type="application\/ld\+json"/.test(match[1])){JSON.parse(match[2]);continue;}
  if(!/\bsrc=/.test(match[1]))new vm.Script(match[2],{filename:name});
 }
 for(const match of html.matchAll(/\.innerHTML\s*=\s*`([\s\S]*?)`/g)) {
  for(const expr of match[1].matchAll(/\$\{([^{}]+)\}/g)) assert(expr[1].startsWith('StorySecurity.html('),`${name}: unsafe interpolation ${expr[1]}`);
 }
}
const middleware = fs.readFileSync(path.join(root,'functions/_middleware.js'),'utf8').replace(/export /g,'');
const edge={URL,Headers,Response};vm.createContext(edge);vm.runInContext(middleware,edge);
for(const privatePath of ['/README.md','/.env','/client_secrets.json','/youtube_token.json','/drafts/20261002_120000/story.json','/lib/config.py','/assets/secrets.json','/static/../.env'])assert.strictEqual(edge.isPublicPath(privatePath),false,privatePath);
for(const publicPath of ['/','/story/good-story/','/stories/20261002_120000/story.json','/static/security.js','/neethi-kathalu/','/favorites.html'])assert.strictEqual(edge.isPublicPath(publicPath),true,publicPath);
(async()=>{
 const blocked=await edge.onRequest({request:new Request('https://www.telugukathalu.in/README.md'),next(){throw Error('Private path reached static assets');}});
 assert.strictEqual(blocked.status,404);
 const allowed=await edge.onRequest({request:new Request('https://www.telugukathalu.in/'),next:async()=>new Response('Home')});
 assert.strictEqual(allowed.status,200);assert.strictEqual(allowed.headers.get('X-Frame-Options'),'DENY');
 console.log('Passed: frontend escaping, URL restrictions, inline script syntax, all dynamic HTML templates, edge public/private routes and response headers.');
})().catch(e=>{console.error(e);process.exitCode=1;});

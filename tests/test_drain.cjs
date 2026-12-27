const fs = require('node:fs'), assert = require('node:assert/strict');
const script = fs.readFileSync(require('node:path').join(__dirname,'../src/player.html'),'utf8').split('<script>')[1].split('</script>')[0];
new Function(script);
const drain = script.slice(script.indexOf('function drain()'),script.indexOf('function pump()'));
const run = new Function('start','batch','reserve',`
let now=0,lastAppend=0,drainPauseUntil=0,gotFrame=true,FPS=60,TARGET=.11,queue=[];
const Date={now:()=>now}, video={videoHeight:1080,currentTime:60,readyState:4};
const sb={timestampOffset:0,buffered:{length:1,end:()=>video.currentTime+start+sb.timestampOffset}};
${drain}
for (let i=0;i<60*30;i++) {
  now=Math.floor(i/batch)*batch*1000/FPS;
  queue.length=batch-i%batch;
  drain();
}
return sb.buffered.end()-video.currentTime;`);
for (const batch of [1,3,6,12]) for(const start of [.06,.9,1.3]) for (const reserve of [0,.1]){
 const actual=run(start,batch,reserve);
 assert.ok(Math.abs(actual-.11-reserve)<.016,{actual});
}
console.log('24 cases OK');

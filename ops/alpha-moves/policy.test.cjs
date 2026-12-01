'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {policy,verifiedSource,makeJob,makeSubtitleRestyleJob,r2ClipKey,reviewedDecision,allowedExamples}=require('./policy.cjs');
const source={channelId:policy.channel.id,videoId:'Buz5IYEe7qM',sourceKind:'youtube_original',channelOwnershipVerified:true,rightsVerified:true,consentVerified:true,generatedByPipeline:false};
const opt={webhookUrl:'https://n8n.miloszspyrka.pl/webhook/alpha-moves-openshorts',webhookSecret:'a'.repeat(40)};
const cand={candidateId:'clip_1',revision:1,rightsVerified:true,consentVerified:true};
const trust={discordSignatureVerified:true,reviewerRoleVerified:true,currentReviewerAuthorized:true};
const dec={candidateId:'clip_1',revision:1,interactionId:'123456789012345',reviewerId:'123456789012345',verdict:'APPROVE'};
test('only exact channel and original YouTube ID can enter',()=>assert.match(verifiedSource(source),/Buz5IYEe7qM$/));
test('foreign channel denied',()=>assert.throws(()=>verifiedSource({...source,channelId:'OTHER'}),/channel mismatch/));
test('rights verification is mandatory',()=>assert.throws(()=>verifiedSource({...source,rightsVerified:false}),/rights/));
test('consent verification is mandatory',()=>assert.throws(()=>verifiedSource({...source,consentVerified:false}),/consent/));
test('looping own unlisted upload is prohibited',()=>assert.throws(()=>verifiedSource({...source,generatedByPipeline:true}),/loop/));
test('unlisted source is denied even with good channel',()=>assert.throws(()=>verifiedSource({...source,youtubePrivacy:'unlisted'}),/unlisted/));
test('job request matches verified OpenShorts tool arguments',()=>{
 const j=makeJob(source,opt);
 assert.equal(j.rpc.params.name,'process_video');
 assert.deepEqual(j.rpc.params.arguments.layouts,['auto']);
 assert.equal(j.rpc.params.arguments.target_clips,5);
 assert.equal(j.rpc.params.arguments.output_format,'vertical');
 assert.equal(j.rpc.params.arguments.clip_min_seconds,20);
 assert.equal(j.rpc.params.arguments.clip_max_seconds,60);
 assert.equal(j.rpc.params.arguments.confirm_rights,true);
 assert.equal(j.rpc.params.arguments.captions,true);
 assert.equal(j.rpc.params.arguments.auto_hook,true);
 assert.equal(j.rpc.params.arguments.force_low_quality,false);
 assert.equal(j.rpc.method,'tools/call');
 assert.ok(!JSON.stringify(j.rpc).includes('publish_clip'));
});
test('retries produce deterministic event key',()=>assert.equal(makeJob(source,opt).dedupeKey,makeJob(source,opt).dedupeKey));
test('callback outside n8n and unsigned callback denied',()=>{
 assert.throws(()=>makeJob(source,{...opt,webhookUrl:'https://evil.example/webhook/test'}),/callback endpoint/);
 assert.throws(()=>makeJob(source,{...opt,webhookSecret:'short'}),/secret/);
});
test('reject forged and unprivileged review',()=>{
 assert.throws(()=>reviewedDecision(cand,dec,{...trust,discordSignatureVerified:false}),/unprivileged/);
 assert.throws(()=>reviewedDecision(cand,dec,{...trust,reviewerRoleVerified:false}),/unprivileged/);
});
test('reject late or cross-candidate review',()=>assert.throws(()=>reviewedDecision(cand,{...dec,revision:0},trust),/stale/));
test('human approve is only unlisted + OpenPost draft; never public publish',()=>{
 const result=reviewedDecision(cand,dec,trust);
 assert.equal(result.next,'YOUTUBE_UNLISTED_THEN_OPENPOST_DRAFT');
 assert.equal(result.canPublicPublish,false);
 assert.equal(result.requiresD1Append,true);
});
test('rejection never goes to YouTube or OpenPost',()=>{
 const result=reviewedDecision(cand,{...dec,verdict:'REJECT'},trust);
 assert.equal(result.next,'RECORD_REJECTION_ONLY');
 assert.equal(result.canPublicPublish,false);
});
test('rework produces new immutable revision',()=>{
 const result=reviewedDecision(cand,{...dec,verdict:'REWORK'},trust);
 assert.equal(result.next,'CREATE_NEW_REVISION');
});
test('balanced examples use only rights-cleared and separately approved redacted lessons',()=>{
 const mk=(i,label)=>({exampleId:String(i),label,category:'psychology',rightsVerified:true,aiReferenceApproved:true,lessonRedacted:'Safe editorial lesson'});
 const all=[...Array.from({length:5},(_,i)=>mk(i,'good')),...Array.from({length:5},(_,i)=>mk(10+i,'rejected')), {...mk(20,'rejected'),reasonCode:'privacy_risk'}, {...mk(21,'good'),aiReferenceApproved:false}, {...mk(22,'good'),containsPrivateMaterial:true}];
 const chosen=allowedExamples(all,'psychology');
 assert.equal(chosen.length,6);
 assert.equal(chosen.filter(x=>x.label==='good').length,3);
 assert.equal(chosen.filter(x=>x.label==='rejected').length,3);
 assert.ok(chosen.every(x=>!Object.hasOwn(x,'rawMedia')));
});
test('R2 keys are scoped and traversal is denied',()=>{
 const sha='a'.repeat(64);
 assert.match(r2ClipKey('Buz5IYEe7qM','candidate_1',sha),/^youtube\/shorts\/UCtfOnblWpo8hh0nlAZkZucg\/Buz5IYEe7qM\/candidate_1-/);
 assert.throws(()=>r2ClipKey('../BAD','candidate_1',sha),/invalid R2/);
});

test('post-render caption styling uses real add_subtitles MCP schema',()=>{
 const r=makeSubtitleRestyleJob('qaJob_123',0);
 assert.equal(r.params.name,'add_subtitles');
 assert.equal(r.params.arguments.job_id,'qaJob_123');
 assert.equal(r.params.arguments.clip_index,0);
 assert.equal(r.params.arguments.preset,'clean');
 assert.equal(r.params.arguments.position,'bottom');
 assert.equal(r.params.arguments.font_size,44);
 assert.equal(r.params.arguments.uppercase,false);
 assert.equal(r.params.arguments.effect,'none');
 assert.equal(r.method,'tools/call');
 assert.ok(!JSON.stringify(r).includes('publish_clip'));
});
test('caption restyle rejects malformed and out-of-range jobs',()=>{
 assert.throws(()=>makeSubtitleRestyleJob('../bad',0),/invalid OpenShorts/);
 assert.throws(()=>makeSubtitleRestyleJob('qaJob_123',16),/invalid clip index/);
});

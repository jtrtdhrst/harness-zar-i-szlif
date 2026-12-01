'use strict';
const {createHash} = require('node:crypto');
const policy = require('./generation-policy.json');
const VIDEO_ID = /^[A-Za-z0-9_-]{11}$/;
const SAFE_PART = /^[A-Za-z0-9_-]{1,128}$/;
const SHA256 = /^[a-f0-9]{64}$/;
function fail(message) { throw new Error('ALPHA_MOVES_GATE: ' + message); }

function verifiedSource(source) {
  if (!source || typeof source !== 'object') fail('source missing');
  if (source.channelId !== policy.channel.id) fail('channel mismatch');
  if (!VIDEO_ID.test(source.videoId || '')) fail('invalid YouTube ID');
  if (source.sourceKind !== 'youtube_original') fail('only original videos are eligible');
  if (source.generatedByPipeline || source.youtubePrivacy === 'unlisted') fail('feedback loop or unlisted source');
  if (source.channelOwnershipVerified !== true || source.rightsVerified !== true) fail('rights/channel not verified');
  if (source.consentVerified !== true) fail('consent not verified');
  return 'https://www.youtube.com/watch?v=' + source.videoId;
}
function makeJob(source, options) {
  const url = verifiedSource(source);
  if (!options || typeof options !== 'object') fail('callback configuration missing');
  let callback;
  try { callback = new URL(options.webhookUrl); } catch { fail('invalid webhook URL'); }
  if (callback.protocol !== 'https:' || callback.hostname !== 'n8n.miloszspyrka.pl' ||
      !callback.pathname.startsWith('/webhook/')) fail('unapproved callback endpoint');
  if (typeof options.webhookSecret !== 'string' || options.webhookSecret.length < 32)
    fail('signed callback secret missing');
  const dedupeKey = createHash('sha256').update([policy.version,source.channelId,source.videoId,'processing'].join('|')).digest('hex');
  return {
    dedupeKey,
    rpc: {
      jsonrpc: '2.0',
      id: dedupeKey.slice(0,20),
      method: 'tools/call',
      params: {
        name: policy.openshorts.process_tool,
        arguments: {
          source_url:url,
          confirm_rights:true,
          ...policy.openshorts.arguments,
          webhook_url:callback.toString(),
          webhook_secret:options.webhookSecret
        }
      }
    }
  };
}
function r2ClipKey(videoId,candidateId,sha256) {
  if (!VIDEO_ID.test(videoId||'') || !SAFE_PART.test(candidateId||'') || !SHA256.test(sha256||'')) fail('invalid R2 key fields');
  return policy.storage.r2ClipPrefix+'/'+policy.channel.id+'/'+videoId+'/'+candidateId+'-'+sha256.slice(0,16)+'.mp4';
}
function reviewedDecision(candidate,decision,trust) {
  if (!candidate || !decision || !trust) fail('review context missing');
  if (trust.discordSignatureVerified !== true || trust.reviewerRoleVerified !== true || trust.currentReviewerAuthorized !== true) fail('unsigned/unprivileged reviewer');
  if (!SAFE_PART.test(decision.interactionId||'') || !SAFE_PART.test(decision.reviewerId||'')) fail('review provenance missing');
  if (candidate.candidateId!==decision.candidateId || candidate.revision!==decision.revision) fail('stale or foreign revision');
  if (candidate.rightsVerified !== true || candidate.consentVerified !== true) fail('media safety not verified');
  if (!policy.hitl.actions.includes(decision.verdict)) fail('invalid verdict');
  if (decision.verdict === 'APPROVE') return {next:'YOUTUBE_UNLISTED_THEN_OPENPOST_DRAFT',canPublicPublish:false,requiresD1Append:true};
  if (decision.verdict === 'REWORK') return {next:'CREATE_NEW_REVISION',canPublicPublish:false,requiresD1Append:true};
  return {next:'RECORD_REJECTION_ONLY',canPublicPublish:false,requiresD1Append:true};
}
function allowedExamples(examples,category) {
  const disallowed = new Set(['trade_signal','unconsented_person','privacy_risk','rights_missing']);
  const list = (Array.isArray(examples)?examples:[]).filter(e =>
    e && e.category===category &&
    e.rightsVerified===true && e.aiReferenceApproved===true &&
    typeof e.lessonRedacted==='string' && e.lessonRedacted.length>0 &&
    !disallowed.has(e.reasonCode) &&
    e.containsPrivateMaterial!==true &&
    (e.label==='good'||e.label==='rejected'));
  return [
    ...list.filter(e=>e.label==='good').slice(0,policy.editor.maxGoodReferences),
    ...list.filter(e=>e.label==='rejected').slice(0,policy.editor.maxRejectedReferences)
  ].map(e=>({exampleId:e.exampleId,label:e.label,category:e.category,lesson:e.lessonRedacted}));
}
function makeSubtitleRestyleJob(jobId,clipIndex) {
  if (typeof jobId!=='string' || !SAFE_PART.test(jobId)) fail('invalid OpenShorts job ID');
  if (!Number.isInteger(clipIndex) || clipIndex<0 || clipIndex>14) fail('invalid clip index');
  return {
    jsonrpc:'2.0',
    id:'caption-'+jobId+'-'+clipIndex,
    method:'tools/call',
    params:{
      name:'add_subtitles',
      arguments:{job_id:jobId,clip_index:clipIndex,...policy.editor.subtitleOptions}
    }
  };
}
module.exports={policy,verifiedSource,makeJob,makeSubtitleRestyleJob,r2ClipKey,reviewedDecision,allowedExamples};

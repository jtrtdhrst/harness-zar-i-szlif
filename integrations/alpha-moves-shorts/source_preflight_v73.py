#!/usr/bin/env python3
"""Read-only verified channel intake readiness, never bypasses YouTube access controls.

Uses official Atom feed for channel ownership, existing signed R2 receipt and creator
approved inbox. Does NOT download YouTube media or create OpenShorts jobs.
"""
import argparse,importlib.util,json,re,xml.etree.ElementTree as ET
from pathlib import Path
from datetime import datetime,timezone
import requests
CHANNEL='UCtfOnblWpo8hh0nlAZkZucg'
ROOT=Path('/home/n8n-dl/.alpha-moves-r2/media-receipts')
APPROVED=Path('/home/n8n-dl/recordings/approved')
MIN_SECONDS=420
FEED='https://www.youtube.com/feeds/videos.xml?channel_id='+CHANNEL
ID=re.compile(r'^[A-Za-z0-9_-]{11}$')
NS={'atom':'http://www.w3.org/2005/Atom','yt':'http://www.youtube.com/xml/schemas/2015'}
def official_feed(video,xml_body):
 if not ID.fullmatch(video):raise ValueError('Malformed video id')
 root=ET.fromstring(xml_body)
 if root.findtext('atom:title',namespaces=NS)!='Marcin AlphaMoves':raise ValueError('Channel title mismatch')
 # The channel feed uses its shortened channel ID; entries contain the full canonical UC id.
 if root.findtext('yt:channelId',namespaces=NS)!=CHANNEL[2:]:raise ValueError('Feed channel mismatch')
 matches=[e for e in root.findall('atom:entry',NS) if e.findtext('yt:videoId',namespaces=NS)==video]
 if len(matches)!=1:raise ValueError('Video not present in creator feed (not proof of different ownership)')
 e=matches[0]
 if e.findtext('yt:channelId',namespaces=NS)!=CHANNEL or e.findtext('atom:id',namespaces=NS)!='yt:video:'+video:raise ValueError('Entry owner/video id mismatch')
 when=datetime.fromisoformat(e.findtext('atom:published',namespaces=NS)).astimezone(timezone.utc)
 if when>datetime.now(timezone.utc):raise ValueError('Future-dated source')
 return {'video_id':video,'channel_id':CHANNEL,'title':e.findtext('atom:title',namespaces=NS),'published_at':when.isoformat(),'ownership':'verified_official_channel_atom_entry'}
def preflight(video,body=None,r2_override=None):
 if not ID.fullmatch(video):raise ValueError('Malformed video id')
 if body is None:
  resp=requests.get(FEED,timeout=16);resp.raise_for_status();body=resp.content
 own=official_feed(video,body)
 skip=ROOT/'skipped'/f'{video}.json';existing=ROOT/f'{video}.json';approved=APPROVED/f'{video}.mp4'
 n=None
 if skip.exists():
  d=json.loads(skip.read_text())
  if d.get('video_id')!=video or d.get('channel_id')!=CHANNEL:raise ValueError('Untrusted historical exclusion')
  n=float(d['durationSeconds'])
 if n is not None and not 0<n<=43200:raise ValueError('Invalid historical source duration')
 if r2_override is None:
  spec=importlib.util.spec_from_file_location('r2_verified','/home/n8n-dl/bin/youtube_r2_ingest.py')
  im=importlib.util.module_from_spec(spec);spec.loader.exec_module(im)
  r2=im.existing(video)
 else:r2=r2_override
 # Refuse symlinks, world-writable inbox content and external paths.
 inbox_ok=approved.is_file() and not approved.is_symlink() and approved.stat().st_size>=1024 and approved.stat().st_mode & 0o002 == 0
 if existing.is_file() and not r2:raise ValueError('Existing owner job but immutable R2 archive missing')
 eligibility='duration_unverified' if n is None else 'eligible' if n>=MIN_SECONDS else 'under_minimum_7_minutes'
 readiness='archived_verified_r2' if r2 else 'approved_creator_mp4_available' if inbox_ok else 'creator_source_unavailable'
 return {**own,'duration_seconds_from_prior_verified_receipt':n,'minimum_duration_seconds':MIN_SECONDS,
         'eligibility':eligibility,'readiness':readiness,'source_available':bool(r2 or inbox_ok),'r2_sha256':r2.get('sha256') if r2 else None,
         'input':('approved_creator_mp4' if inbox_ok else 'signed_r2' if r2 else 'none'),
         'automatically_downloaded':False,'published':False}
def main():
 p=argparse.ArgumentParser();p.add_argument('video_id');args=p.parse_args()
 print(json.dumps(preflight(args.video_id),ensure_ascii=False))
if __name__=='__main__':main()

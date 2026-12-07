#!/usr/bin/env python3
"""FFmpeg entry points for untrusted media: only local audio/video containers."""
import os
import sys

name = os.path.basename(sys.argv[0])
args = sys.argv[1:]
if name not in ('ffmpeg','ffprobe'):
    sys.exit(2)
# Exclude demuxers that interpret a file as a list of URLs or local paths.
formats = 'mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,ogg,mp3,aac,flac,wav,avi,flv,mpegts,mpeg,asf,aiff,ac3,ape,wv'
limits = ['-protocol_whitelist','file','-format_whitelist',formats]
if name == 'ffprobe' and args and args[-1].startswith('file:'):
    args = args[:-1] + limits + args[-1:]
elif name == 'ffmpeg':
    args = [part for arg in args for part in (limits + [arg] if arg == '-i' else [arg])]
os.execv('/usr/bin/'+name, [name, *args])

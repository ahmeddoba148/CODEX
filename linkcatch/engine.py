"""Isolated yt-dlp process. Only JSON result/progress is written to stdout."""
import sys, json, socket, os, re
from pathlib import Path
from html.parser import HTMLParser

from public_network import public_url, public_address

_original_connect = socket.socket.connect
_original_connect_ex = socket.socket.connect_ex
def check_address(address):
    public_address(address)
def safe_connect(self, address):
    return _original_connect(self, public_address(address))
def safe_connect_ex(self, address):
    return _original_connect_ex(self, public_address(address))

import yt_dlp
from urllib.parse import urlsplit, urlencode
from urllib.request import Request, urlopen
from yt_dlp.networking.impersonate import ImpersonateTarget
from yt_dlp.networking._urllib import UrllibRH, RedirectHandler
from yt_dlp.downloader.external import FFmpegFD
from yt_dlp.utils import parse_duration

# For open-web URLs, keep every connect (including redirects and HLS fragments)
# in the guarded stdlib transport. FFmpeg is only used on local media files.
class PublicYoutubeDL(yt_dlp.YoutubeDL):
    def build_request_director(self, handlers, preferences=None):
        return super().build_request_director([UrllibRH])

    def urlopen(self, req):
        public_url(req if isinstance(req, str) else req.url)
        if not isinstance(req, str) and hasattr(req, 'proxies'):
            req.proxies = {'all': '__noproxy__'}
        return super().urlopen(req)

def guard_redirects():
    original = RedirectHandler.redirect_request
    def redirect(self, req, fp, code, msg, headers, newurl):
        public_url(newurl)
        return original(self, req, fp, code, msg, headers, newurl)
    RedirectHandler.redirect_request = redirect

def forbid_network_ffmpeg(*args, **kwargs):
    raise ValueError('UNSUPPORTED')

def on_domain(host, *domains):
    return any(host == domain or host.endswith('.'+domain) for domain in domains)

SNAP_HOSTS = ('snapchat.com', 'www.snapchat.com')
SNAP_MEDIA_HOSTS = ('cf-st.sc-cdn.net', 'bolt-gcdn.sc-cdn.net')
SNAP_POST = re.compile(r'/(?:@[^/]+/)?spotlight/([A-Za-z0-9_-]+)/?')
SNAP_SHARE = re.compile(r'/t/[A-Za-z0-9_-]+/?')

class SpotlightMetadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.videos = []
        self.in_json_ld = False

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == 'script':
            self.in_json_ld = fields.get('type') == 'application/ld+json'
        if tag != 'meta': return
        key = fields.get('property') or ''
        if key.startswith('og:') and fields.get('content'):
            self.meta.setdefault(key, fields['content'])

    def handle_endtag(self, tag):
        if tag == 'script': self.in_json_ld = False

    def handle_data(self, data):
        if not self.in_json_ld: return
        try:
            item = json.loads(data)
        except (ValueError, RecursionError):
            return
        if isinstance(item, dict) and item.get('@type') == 'VideoObject':
            self.videos.append(item)

def spotlight_info(url, resolved, html):
    original = urlsplit(url)
    final = urlsplit(resolved)
    match = SNAP_POST.fullmatch(final.path)
    requested = SNAP_POST.fullmatch(original.path)
    if final.scheme != 'https' or final.hostname not in SNAP_HOSTS or not match:
        raise ValueError('UNAVAILABLE')
    if requested and requested[1] != match[1]:
        raise ValueError('UNAVAILABLE')
    parser = SpotlightMetadata()
    parser.feed(html)
    meta = parser.meta
    if meta.get('og:video:type') != 'video/mp4':
        raise ValueError('NO_FORMATS')
    media = public_url(meta.get('og:video:secure_url') or meta.get('og:video') or '')
    target = urlsplit(media)
    if target.scheme != 'https' or target.hostname not in SNAP_MEDIA_HOSTS:
        raise ValueError('NO_FORMATS')
    height = meta.get('og:video:height') or ''
    details = next((item for item in parser.videos if item.get('contentUrl') == media), {})
    title, duration = details.get('name'), details.get('duration')
    return dict(id=match[1], title=(title if isinstance(title, str) else None) or meta.get('og:title') or 'Snapchat Spotlight',
                duration=parse_duration(duration) if isinstance(duration, str) else None,
                extractor_key='SnapchatSpotlight', thumbnail=meta.get('og:image'),
                formats=[dict(format_id='spotlight', url=media, ext='mp4', protocol='https',
                              height=int(height) if re.fullmatch(r'[0-9]{1,4}', height) else None)])

def extract_video(ydl, url, guarded):
    parts = urlsplit(url)
    if (guarded and parts.scheme == 'https' and parts.hostname in SNAP_HOSTS
            and (SNAP_POST.fullmatch(parts.path) or SNAP_SHARE.fullmatch(parts.path))):
        with ydl.urlopen(url) as response:
            page = response.read(2*1024*1024+1)
            if len(page) <= 2*1024*1024:
                try:
                    return spotlight_info(url, response.url, page.decode('utf-8', errors='replace'))
                except ValueError:
                    pass
    return ydl.extract_info(url, download=False)

# The existing provider profiles use browser impersonation only on their
# established permalink routes. All other URLs use the guarded transport.
def legacy_profile(url):
    parts=urlsplit(url);host=(parts.hostname or '').lower()
    return (
        host in ('youtube.com','www.youtube.com','m.youtube.com','music.youtube.com') and (
            parts.path == '/watch' and bool(re.search(r'(?:^|&)v=[a-zA-Z0-9_-]{11}(?:&|$)',parts.query))
            or bool(re.fullmatch(r'/(?:shorts|embed|live)/[a-zA-Z0-9_-]{11}/?',parts.path)))
        or host in ('youtu.be','www.youtu.be') and bool(re.fullmatch(r'/[a-zA-Z0-9_-]{11}/?',parts.path))
        or host in ('facebook.com','www.facebook.com','m.facebook.com','web.facebook.com') and bool(re.search(r'/(?:reel|videos)/[0-9]+(?:/|$)|^/(?:watch/?|video.php)$',parts.path))
        or host == 'fb.watch' and bool(re.fullmatch(r'/[\w-]+/?',parts.path))
    ) and parts.scheme=='https'

WARNINGS=[]
class QuietLogger:
    def debug(self, msg): pass
    def warning(self, msg): WARNINGS.append(str(msg))
    def error(self, msg): pass

def emit(data):
    print(json.dumps(data, ensure_ascii=False), flush=True)

def options():
    return dict(quiet=True, no_warnings=False, logger=QuietLogger(), noplaylist=True,
        skip_download=True, socket_timeout=15, retries=1, fragment_retries=1,
        extractor_retries=1, cachedir=False, playlistend=1, hls_prefer_native=True,
        js_runtimes={'deno': {}}, max_filesize=300*1024*1024,
        allowed_extractors=['default', '-generic'],
        format='bestvideo+bestaudio/best/best*')

def safe_format_id(f):
    fid=str(f['format_id'])
    return fid if re.fullmatch(r'[a-zA-Z0-9_.-]+',fid) else format_choice(f)

def format_choice(f):
    # Exact ID comparison handles format IDs that contain syntax characters.
    return 'best*[format_id=' + json.dumps(str(f['format_id'])) + ']'

MEDIA_EXTENSIONS = frozenset('mp4 m4a m4v m4b mov mkv webm ogg ogv oga ogx opus mp3 aac flac wav avi flv ts mpeg mpg wmv wma asf aiff aif ac3 ape wv 3gp 3g2'.split())

def usable_format(f):
    if not f.get('url') or f.get('has_drm') or f.get('protocol') not in ('https','http','m3u8_native','m3u8','http_dash_segments'):
        return False
    if (f.get('ext') or '').lower() not in MEDIA_EXTENSIONS:
        return False
    try:
        public_url(f['url'])
    except (ValueError,TypeError,UnicodeError):
        return False
    return True

def normalize(info):
    if not info or info.get('_type') in ('playlist', 'multi_video'):
        raise ValueError('PLAYLIST')
    if info.get('is_live') or info.get('live_status') in ('is_live', 'is_upcoming'):
        raise ValueError('LIVE')
    if (info.get('duration') or 0) > 1200:
        raise ValueError('TOO_LONG')
    if info.get('has_drm'):
        raise ValueError('DRM')
    candidates = info.get('formats') or ([dict(info, format_id=info.get('format_id') or 'best')] if info.get('url') and info.get('ext') else [])
    formats = [f for f in candidates if usable_format(f)]
    # Audio-only HLS renditions can omit acodec. vcodec='none' still identifies
    # them as audio; dropping them produces silent Twitter downloads.
    audio = [f for f in formats if f.get('vcodec') == 'none' and f.get('acodec') != 'none']
    aud = max(audio, key=lambda f:(f.get('ext')=='m4a', f.get('abr') or f.get('tbr') or 0), default=None)
    grouped = {}
    for f in formats:
        if f.get('vcodec') == 'none' or f.get('ext') in ('m4a','mp3','aac','opus','ogg','wav'): continue
        h = int(f.get('height') or 0)
        key = h or 'original'
        score = (f.get('ext')=='mp4', str(f.get('vcodec')).startswith(('avc','h264')), f.get('tbr') or 0)
        if key not in grouped or score > grouped[key][0]: grouped[key] = (score, f)
    result, selectors = [], {}
    for key, (_, f) in sorted(grouped.items(), key=lambda item: item[0] if isinstance(item[0], int) else 0, reverse=True):
        has_audio = f.get('acodec') != 'none'
        merge = not has_audio and aud is not None
        ext = ('mp4' if f.get('ext')=='mp4' and aud.get('ext') in ('m4a','mp4') else 'mkv') if merge else (f.get('ext') or 'mp4')
        fid = safe_format_id(f)
        selector = fid+'+'+safe_format_id(aud) if merge else fid
        size = f.get('filesize') or f.get('filesize_approx')
        if merge:
            asize = aud.get('filesize') or aud.get('filesize_approx')
            size = size+asize if size and asize else None
        if size and size > 300*1024*1024: continue
        oid = 'v'+str(len(result))
        result.append(dict(id=oid, kind='video', label=f'{key}p' if isinstance(key,int) else 'الجودة الأصلية',
            ext=ext, size=size, fps=f.get('fps'), audio=has_audio or merge,
            approximate=not bool(f.get('filesize')) or merge))
        selectors[oid] = dict(format=selector, merge_output_format=ext)
    if aud:
        result.append(dict(id='audio',kind='audio',label='الصوت الأصلي',ext=aud.get('ext') or 'm4a',size=aud.get('filesize') or aud.get('filesize_approx'),approximate=not bool(aud.get('filesize'))))
        selectors['audio'] = dict(format=safe_format_id(aud))
    if any(f.get('acodec') != 'none' for f in formats):
        result.append(dict(id='mp3',kind='audio',label='الصوت فقط',ext='mp3',size=None,approximate=True))
        # Prefer audio-only, then the smallest muxed stream with audio rather
        # than downloading the highest quality picture to discard it.
        muxed = [f for f in formats if f not in audio and f.get('acodec') != 'none']
        muxed.sort(key=lambda f: (not bool(f.get('acodec')), f.get('height') or 0, f.get('tbr') or 0))
        choices = ([format_choice(aud)] if aud else []) + [format_choice(f) for f in muxed[:3]]
        selectors['mp3'] = dict(format='/'.join(choices or ['bestaudio/best']), postprocessors=[{'key':'FFmpegExtractAudio','preferredcodec':'mp3','preferredquality':'192'}])
    if not result: raise ValueError('NO_FORMATS')
    thumbs = info.get('thumbnails') or []
    thumb = info.get('thumbnail') or (thumbs[-1].get('url') if thumbs else None)
    if thumb and not thumb.startswith('https://'): thumb = None
    return dict(title=(info.get('title') or 'فيديو')[:300], uploader=(info.get('uploader') or info.get('channel') or '')[:150],
        duration=info.get('duration'),thumbnail=thumb,platform=info.get('extractor_key') or info.get('extractor') or '',options=result), selectors

def youtube_profile(name):
    if name=='pot':
        return {'extractor_args':{'youtube':{'player_client':['mweb']},'youtubepot-bgutilscript':{'server_home':[os.getenv('BGUTIL_HOME','/opt/bgutil/server')]}}}
    return {}

def extraction_profile(name):
    if name=='twitter_syndication':
        return {'extractor_args':{'twitter':{'api':['syndication']}}}
    return youtube_profile(name)

def tiktok_resolver_info(url, response):
    data=response.get('data') or {}
    requested=re.search(r'/video/(\d+)',url)
    video_id=str(data.get('id') or '')
    if response.get('code')!=0:
        raise ValueError('UNAVAILABLE')
    if not video_id.isdigit() or requested and requested[1]!=video_id:
        raise ValueError('RESOLVER_FAILED: VIDEO_ID_MISMATCH')
    # Some posts return wmplay on an API host outside our accepted media CDNs.
    # Try every supplied copy before rejecting a valid post. Keep the destination
    # allowlist and ID binding intact; never accept an arbitrary client URL.
    for key in ('wmplay','play'):
        media=data.get(key)
        if not isinstance(media,str):continue
        try:
            target=urlsplit(media)
            if (target.scheme=='https' and target.hostname and not target.username
                and not target.password and target.port in (None,443)
                and re.search(r'(^|\.)(?:tiktokcdn(?:-[a-z0-9]+)?\.com|muscdn\.com)$',target.hostname)):
                break
        except ValueError:
            pass
    else:
        raise ValueError('RESOLVER_FAILED: NO_ACCEPTED_MEDIA_URL')
    info=dict(id=video_id,title=data.get('title') or 'فيديو',duration=data.get('duration'),
        uploader=(data.get('author') or {}).get('nickname') or '',extractor_key='TikTok',
        webpage_url=url,formats=[dict(format_id='resolver',url=media,ext='mp4',protocol='https',
            filesize=data.get('wm_size' if key=='wmplay' else 'size') or None)])
    cover=data.get('cover')
    if isinstance(cover,str) and cover.startswith('https://') and len(cover)<=4096:
        info['thumbnail']=cover
    normalize(info)  # Retain duration and size restrictions for the fallback too.
    return info

def resolve_tiktok(url):
    endpoint='https://www.tikwm.com/api/?'+urlencode({'url':url})
    with urlopen(Request(endpoint,headers={'User-Agent':'LinkCatch/1.0','Accept':'application/json'}),timeout=25) as response:
        raw=response.read(1024*1024+1)
    if len(raw)>1024*1024:raise ValueError('UNAVAILABLE')
    return tiktok_resolver_info(url,json.loads(raw))

def analyze_video(url, base, downloader=None):
    downloader=downloader or yt_dlp.YoutubeDL
    host=(urlsplit(url).hostname or '').lower()
    youtube=on_domain(host,'youtube.com','youtu.be','youtube-nocookie.com')
    # Prefer the release's maintained YouTube defaults and signed CDN formats.
    # Retain the existing mweb profile when the normal route exposes no media.
    if youtube:
        profiles=['default','pot'] if downloader is not PublicYoutubeDL else ['default']
    elif on_domain(host,'x.com','twitter.com'):
        profiles=['default','twitter_syndication']
    else:
        profiles=['default']
    last=None
    for profile in profiles:
        opt=dict(base)
        if profile!='default':opt.update(extraction_profile(profile))
        if downloader is PublicYoutubeDL:opt.pop('impersonate',None)
        try:
            with downloader(opt) as ydl:
                info=extract_video(ydl,url,downloader is PublicYoutubeDL)
            public, selectors=normalize(info)
            if profile!='default':
                for selector in selectors.values():selector['_profile']=profile
            return public, selectors, ydl.sanitize_info(info)
        except Exception as exc:
            last=exc
            if isinstance(exc,ValueError) and str(exc) in ('PLAYLIST','LIVE','TOO_LONG','DRM','BLOCKED_ADDRESS'):
                raise
            if profile=='default':
                if on_domain(host,'tiktok.com') and any(s in str(exc).lower() for s in ('blocked','403','429','10204')):
                    try:
                        info=resolve_tiktok(url)
                        public,selectors=normalize(info)
                        for selector in selectors.values():selector['_provider']='tikwm'
                        return public,selectors,info
                    except Exception as resolver_error:
                        WARNINGS.append('Public resolver failed: '+str(resolver_error)[:200])
                if len(profiles)==1:raise
    raise last

def main():
    data = json.load(sys.stdin)
    data['url'] = public_url(data['url'])
    socket.socket.connect = safe_connect
    socket.socket.connect_ex = safe_connect_ex
    opt = options()
    downloader=yt_dlp.YoutubeDL
    if not legacy_profile(data['url']):
        os.environ['YTDLP_NO_PLUGINS']='1'
        downloader=PublicYoutubeDL
        guard_redirects()
        FFmpegFD.real_download=forbid_network_ffmpeg
        opt.update(allowed_extractors=['default'], proxy='', enable_file_urls=False, js_runtimes={},
                   external_downloader={'default':'native'}, skip_unavailable_fragments=False,
                   ffmpeg_location=os.getenv('LOCAL_MEDIA_TOOLS','/app/local-media-tools'))
    host=(urlsplit(data['url']).hostname or '').lower()
    if downloader is yt_dlp.YoutubeDL and on_domain(host,'facebook.com','fb.watch'):
        opt['impersonate']=ImpersonateTarget.from_str('chrome-99')
    if data['action']=='analyze':
        media=None
        if on_domain(host,'tiktok.com') and data.get('resolver'):
            try:
                media=tiktok_resolver_info(data['url'],data['resolver'])
                public,selectors=normalize(media)
                for selector in selectors.values():selector['_provider']='tikwm'
            except (ValueError,TypeError,AttributeError):
                media=None
        if media is None:
            public, selectors, media = analyze_video(data['url'], opt, downloader)
        emit(dict(result=public, selectors=selectors, media=media))
    else:
        output=Path(data['directory']).resolve()
        def progress(event):
            total=sum(p.stat().st_size for p in output.rglob('*') if p.is_file())
            if total>300*1024*1024: raise ValueError('TOO_LARGE')
            if event.get('status')=='downloading':
                size=event.get('total_bytes') or event.get('total_bytes_estimate')
                pct=round(100*event.get('downloaded_bytes',0)/size,1) if size else None
                emit(dict(progress=pct,status='downloading'))
            elif event.get('status')=='finished': emit(dict(progress=None,status='processing'))
        selector=dict(data['selector'])
        provider=selector.pop('_provider',None)
        profile=selector.pop('_profile',None)
        if profile:opt.update(extraction_profile(profile))
        if downloader is PublicYoutubeDL:opt.pop('impersonate',None)
        mp3=any(pp.get('preferredcodec')=='mp3' for pp in selector.get('postprocessors',[]))
        opt.update(selector)
        opt.update(skip_download=False, outtmpl=str(output/'video.%(ext)s'), progress_hooks=[progress],
            continuedl=False, restrictfilenames=True, concurrent_fragment_downloads=1,
            match_filter=lambda info,**kw: 'TOO_LONG' if (info.get('duration') or 0)>1200 or info.get('is_live') else None)
        def download_media(ydl, info):
            normalize(info)
            if info.get('formats'):
                info['formats']=[f for f in info['formats'] if usable_format(f)]
            ydl.process_ie_result(info,download=True)

        with downloader(opt) as ydl:
            if data.get('media'):
                try:
                    download_media(ydl,data['media'])
                except Exception:
                    for partial in output.iterdir():
                        if partial.is_file():partial.unlink()
                    if provider=='tikwm':download_media(ydl,resolve_tiktok(data['url']))
                    else:
                        fresh=extract_video(ydl,data['url'],downloader is PublicYoutubeDL)
                        download_media(ydl,fresh)
            else:
                fresh=extract_video(ydl,data['url'],downloader is PublicYoutubeDL)
                download_media(ydl,fresh)
        files=[p for p in output.iterdir() if p.is_file() and p.suffix not in ('.part','.ytdl','.json')]
        if len(files)!=1: raise ValueError('DOWNLOAD_FAILED')
        if files[0].stat().st_size>300*1024*1024: raise ValueError('TOO_LARGE')
        if mp3 and files[0].suffix.lower()!='.mp3':raise ValueError('NO_AUDIO')
        emit(dict(file=files[0].name))

if __name__=='__main__':
    try: main()
    except Exception as exc:
        message=str(exc)
        if WARNINGS: message+=' | '+ ' | '.join(WARNINGS[-4:])
        code=next((c for c in ('TOO_LONG','TOO_LARGE','DRM','LIVE','PLAYLIST','NO_FORMATS','UNAVAILABLE','RESOLVER_FAILED','BLOCKED_ADDRESS','NO_AUDIO') if c in message),None)
        lower=message.lower()
        if not code:
            if any(x in lower for x in ('audio codec not found','unable to obtain file audio codec','does not contain any stream','no audio stream')):code='NO_AUDIO'
            elif 'non-public network destination' in lower:code='BLOCKED_ADDRESS'
            elif any(x in lower for x in ('login','sign in','cookies','private','not a bot','confirm your age')): code='AUTH_REQUIRED'
            elif '404' in lower or 'not available' in lower or 'not found' in lower: code='UNAVAILABLE'
            elif 'unsupported' in lower: code='UNSUPPORTED'
            elif any(x in lower for x in ('403','429','blocked','forbidden','rate-limit')): code='PLATFORM_BLOCKED'
            elif any(x in lower for x in ('timed out','timeout')): code='TIMEOUT'
            else: code='EXTRACTION_FAILED'
        diagnostic=re.sub(r'https?://[^\s]+', '<url>', message)[:900]
        emit(dict(error=code, diagnostic=diagnostic))
        sys.exit(1)

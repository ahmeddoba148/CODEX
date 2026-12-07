# LinkCatch Engine

Python/FastAPI + yt-dlp + FFmpeg + Deno. Intended for one private LinkCatch Site.

## Deploy on Render

Create a Docker web service from this folder. If this folder is `linkcatch` in the repository, set Docker context to `linkcatch` and Dockerfile path to `linkcatch/Dockerfile`. Select the Free plan and set `ENGINE_API_KEY` to at least 32 cryptographically random characters. Set health check path to `/health`.

Configure the Site runtime secrets `ENGINE_URL` (the HTTPS Render origin) and `ENGINE_API_KEY` (same value), then redeploy the Site.

Do not expose the API key to browser code. The Site proxies only fixed API paths, and downloads stream through the proxy. No cookies, browser profiles, login credentials or DRM bypass are used. Public videos may still be restricted by platform anti-bot rules or cloud IP blocks. Public HTTP(S) pages, embeds and direct media can be analyzed, including domains outside the social platforms list. Availability depends on yt-dlp and each source. Open-web requests use the guarded stdlib transport, with checks on redirects, DNS and actual connections; FFmpeg/FFprobe consume local media only.

Jobs are ephemeral with a 30-minute TTL. Restarting the service invalidates jobs. Downloads allow 20-minute videos, 300 MiB total output, one concurrent worker, 8 queued/running jobs and 64 retained job records. Free Render instances may sleep; the frontend displays a wake-up state. This is not a high-volume public service.

The yt-dlp release, token plugin, token-provider image and Deno are pinned. Update them together after checking platform regressions. The token provider runs as an on-demand local script; no unauthenticated token-server port is exposed. Extracted media metadata is retained privately in job memory and reused for downloads. Downloads refresh the source once if the cached media URL fails.

For public Snapchat Spotlight posts, prefer the MP4 advertised by the current page's Open Graph metadata. Use the guarded transport for the post and file, verify that the redirected post keeps the original video ID when present, and accept video only from the expected Snapchat CDN hosts. Fall back to yt-dlp for earlier page layouts.

## Local

Install FFmpeg and Deno, run `pip install -r requirements.txt`, set `ENGINE_API_KEY`, then `uvicorn app:app --host 127.0.0.1 --port 10000`. For open-web media conversion, mirror the Dockerfile's local-media-tools symlinks and set `LOCAL_MEDIA_TOOLS` to that directory.

TikTok IP-block failures retry once using the public TikWM resolver. This shares only the public post URL with TikWM, prefers the watermarked video and retains all size/duration limits. Availability depends on that external API; only public media are supported. The phone can resolve the public post without credentials when datacenter requests fail. Resolver media must match a TikTok-owned HTTPS CDN host and the requested video ID.

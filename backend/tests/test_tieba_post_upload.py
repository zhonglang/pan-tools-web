import httpx

from app.adapters.tieba_post import (
    TiebaPostError,
    _embed_image_bbcode,
    create_thread,
    format_tieba_rich_text,
    is_heif_bytes,
    is_uploadable_image,
    jpeg_dimensions,
    list_liked_forums,
    pick_forum_name,
    prepare_image_for_upload,
    resolve_forum,
    upload_image,
)


class FakeTransport(httpx.BaseTransport):
    def __init__(self, handlers):
        self.handlers = handlers
        self.requests: list[httpx.Request] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        for prefix, responder in self.handlers:
            if prefix in url:
                return responder(request)
        return httpx.Response(404, text="missing")


def test_is_uploadable_image_rejects_heic_ftyp():
    assert is_uploadable_image(b"\xff\xd8\xff\xe0" + b"0" * 20)
    heif = b"\x00\x00\x00\x18ftypheic" + b"0" * 40
    assert not is_uploadable_image(heif)
    assert is_heif_bytes(heif)


def test_format_tieba_rich_text_uses_br_token():
    assert (
        format_tieba_rich_text("渡：a\n跨：b\n汛：c")
        == "渡：a[br]跨：b[br]汛：c"
    )
    assert format_tieba_rich_text("已有[br]标记") == "已有[br]标记"


def test_embed_image_bbcode_includes_pic_type_and_size():
    tag = _embed_image_bbcode(
        {
            "url": "http://tiebapic.baidu.com/forum/pic/item/abc.jpg",
            "width": "1267",
            "height": "1841",
        }
    )
    assert tag.startswith("[img pic_type=0 width=560 height=")
    assert tag.endswith("]https://tiebapic.baidu.com/forum/pic/item/abc.jpg[/img]")
    # 1841 * 560 / 1267 ≈ 814
    assert "height=814]" in tag


def test_pick_forum_name_defaults_to_first_and_validates():
    forums = [
        {"name": "ai漫剧", "fid": "1"},
        {"name": "短剧", "fid": "2"},
    ]
    assert pick_forum_name(forums) == "ai漫剧"
    assert pick_forum_name(forums, "短剧") == "短剧"
    assert pick_forum_name(forums, "短剧吧") == "短剧"
    try:
        pick_forum_name(forums, "不存在")
        assert False, "expected error"
    except TiebaPostError as error:
        assert "关注" in str(error)


def test_list_liked_forums_from_newmoindex():
    def moindex(_request):
        return httpx.Response(
            200,
            json={
                "error": "success",
                "data": {
                    "like_forum": [
                        {"forum_name": "ai漫剧", "forum_id": 28257604},
                        {"forum_name": "短剧", "forum_id": 83467},
                    ]
                },
            },
        )

    client = httpx.Client(
        transport=FakeTransport([("mo/q/newmoindex", moindex)])
    )
    forums = list_liked_forums(client, "BDUSS=demo")
    assert [row["name"] for row in forums] == ["ai漫剧", "短剧"]
    assert forums[0]["fid"] == "28257604"


def test_resolve_forum_strips_trailing_ba():
    def fid_api(request: httpx.Request):
        fname = request.url.params.get("fname")
        if fname == "漫剧吧":
            return httpx.Response(200, json={"no": 0, "data": {"fid": 0}})
        if fname == "漫剧":
            return httpx.Response(200, json={"no": 0, "data": {"fid": 15429362}})
        return httpx.Response(200, json={"no": 1})

    client = httpx.Client(
        transport=FakeTransport([("fnameShareApi", fid_api)])
    )
    kw, fid = resolve_forum(client, "BDUSS=demo", "漫剧吧")
    assert kw == "漫剧"
    assert fid == "15429362"


def test_upload_image_uses_uploadphotos_and_imgtbs():
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 64

    def imgtbs(_request):
        return httpx.Response(
            200, json={"no": 0, "data": {"tbs": "img-tbs-1", "is_login": 0}}
        )

    def upload(request: httpx.Request):
        assert request.url.params.get("tbs") == "img-tbs-1"
        assert request.url.params.get("fid") == "15429362"
        body = request.read()
        assert b'name="file"' in body
        return httpx.Response(
            200,
            json={
                "err_no": 0,
                "info": {
                    "pic_id_encode": "abc123",
                    "fullpic_width": 100,
                    "fullpic_height": 200,
                },
            },
        )

    transport = FakeTransport(
        [
            ("dc/common/imgtbs", imgtbs),
            ("uploadphotos.baidu.com/upload/pic", upload),
        ]
    )
    client = httpx.Client(transport=transport)
    uploaded = upload_image(client, "BDUSS=demo", "cover.jpg", jpeg, fid="15429362")
    assert uploaded["url"] == "http://imgsa.baidu.com/forum/pic/item/abc123.jpg"
    assert uploaded["width"] == "100"


def test_create_thread_embeds_bbcode_and_converts_newlines():
    jpeg = b"\xff\xd8\xff\xe0" + b"0" * 64
    # unconvertible garbage (not heif) should be skipped
    garbage = b"not-an-image" + b"0" * 40

    def tbs(_request):
        return httpx.Response(200, json={"is_login": 1, "tbs": "post-tbs"})

    def fid_api(_request):
        return httpx.Response(200, json={"no": 0, "data": {"fid": 9}})

    def imgtbs(_request):
        return httpx.Response(
            200, json={"no": 0, "data": {"tbs": "img-tbs", "is_login": 0}}
        )

    def upload(_request):
        return httpx.Response(
            200,
            json={
                "err_no": 0,
                "info": {
                    "pic_id_encode": "pic999",
                    "fullpic_width": 800,
                    "fullpic_height": 600,
                },
            },
        )

    def thread_add(request: httpx.Request):
        body = request.read().decode("utf-8")
        assert "content=" in body
        assert "pic999" in body
        assert "pic_type" in body
        assert "%5Bbr%5D" in body or "[br]" in body
        return httpx.Response(
            200,
            json={"no": 0, "data": {"tid": "11245"}},
        )

    transport = FakeTransport(
        [
            ("dc/common/tbs", tbs),
            ("fnameShareApi", fid_api),
            ("dc/common/imgtbs", imgtbs),
            ("uploadphotos.baidu.com/upload/pic", upload),
            ("thread/add", thread_add),
        ]
    )
    client = httpx.Client(transport=transport)
    posted = create_thread(
        client,
        "BDUSS=demo",
        forum="漫剧",
        title="标题",
        content="第一段\n第二段",
        images=[("bad.jpg", garbage), ("ok.jpg", jpeg)],
    )
    assert posted["tid"] == "11245"
    assert posted["forum"] == "漫剧"


def test_prepare_image_converts_real_heif_when_tools_exist():
    from pathlib import Path

    sample = Path(
        "data/weibo_uploads/29fcd3f6d71345eb8032cd6fb0ba31ef/6/"
        "01_img-1796058772163958dceed3d0cc1c21e90e06c3ccf5f65651f3a6a90bf2dadd6f4078e39f6da45.jpg"
    )
    if not sample.is_file():
        return
    raw = sample.read_bytes()
    assert is_heif_bytes(raw)
    assert not is_uploadable_image(raw)
    prepared = prepare_image_for_upload(sample.name, raw)
    if prepared is None:
        # CI without sips/ffmpeg
        return
    name, data, content_type = prepared
    assert name.endswith(".jpg")
    assert content_type == "image/jpeg"
    assert data.startswith(b"\xff\xd8\xff")
    # sips/pillow 应合成完整 HEIC grid，而不是 ffmpeg 的 512 分块
    dims = jpeg_dimensions(data)
    assert dims is not None
    width, height = dims
    assert width >= 1000 or height >= 1000
    assert not (width <= 512 and height <= 512)


def test_prepare_image_converts_heif_via_pillow_without_sips_or_ffmpeg(monkeypatch):
    import io

    from PIL import Image
    from pillow_heif import register_heif_opener

    register_heif_opener()
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), color=(40, 140, 120)).save(buf, format="HEIF")
    heif_bytes = buf.getvalue()
    assert is_heif_bytes(heif_bytes)
    assert not is_uploadable_image(heif_bytes)

    # 模拟 Linux Docker 容器：无 sips 也无 ffmpeg，完全依赖 pillow-heif
    monkeypatch.setattr("app.adapters.tieba_post.shutil.which", lambda _cmd: None)
    prepared = prepare_image_for_upload("cover.jpg", heif_bytes)
    assert prepared is not None
    name, data, content_type = prepared
    assert name.endswith(".jpg")
    assert content_type == "image/jpeg"
    assert data.startswith(b"\xff\xd8\xff")
    assert jpeg_dimensions(data) == (320, 240)

"""
Trang giả theo ĐÚNG khuôn hai nguồn đo ngày 30/11/2026 (tên lớp, thẻ, thứ tự). Số hiệu và trích yếu hư cấu.
"""

from __future__ import annotations


def hang(so: str, ngay: str, trich: str, docid: int) -> str:
    return f"""<tr>
  <td><a href='/?pageid=27160&docid={docid}'><span class="code">{so} </span><span class="issue-v2">{ngay}</span></a></td>
  <td><span class="issued-date">{ngay}</span></td>
  <td><a href='/?pageid=27160&docid={docid}'><span class="substract">{trich}</span></a>
    <div class="bl-issue-date"><span class="issued-date issued-date-inside">{ngay}</span></div>
    <div class="bl-doc-files"><div class="bl-doc-file"><a href="https://datafiles.chinhphu.vn/x.pdf">Tài liệu đính kèm</a></div></div></td>
</tr>"""


PHAN_TRANG = """<tr class="grid-pager"><td colspan="3"><table><tr><td><span>1</span></td>
<td><a href="javascript:__doPostBack('x','Page$2')">2</a></td></tr></table></td></tr>"""

MAC_DINH = [("12/2099/TT-BTC", "29/11/2026", "Hướng dẫn về thuế thử nghiệm", 3), ("07/2099/TT-BYT", "28/11/2026", "Quy định chuyên môn y tế", 2)]


def trang_cong(cac=MAC_DINH, them: str = "") -> str:
    than = "".join(hang(*c) for c in cac)
    return f"""<html><body><table><tr><td><span class="code">KHÔNG PHẢI VĂN BẢN</span></td></tr></table>
<table class="table search-condition"><tr><td>Tìm</td></tr></table>
<table class="table search-result"><tr><th>Số ký hiệu</th><th>Ngày ban hành</th><th>Trích yếu</th></tr>{than}{them}{PHAN_TRANG}</table></body></html>"""


def muc(slug: str, ngay: str, trich: str) -> str:
    url = f"https://congbao.chinhphu.vn/van-ban/{slug}.htm"
    return f"<item><title></title><description><![CDATA[{trich}]]></description><pubDate>{ngay}</pubDate><link>{url}</link></item>"


RSS_MAC_DINH = [("thong-tu-so-12-2099-tt-btc-111", "Sun, 29 Nov 2026 00:00:00 GMT", "Hướng dẫn về thuế thử nghiệm"),
                ("nghi-dinh-so-9-2099-nd-cp-110", "Thu, 19 Nov 2026 00:00:00 GMT", "Quy định về lao động thử nghiệm")]


def rss(cac=RSS_MAC_DINH) -> bytes:
    than = "".join(muc(*c) for c in cac)
    return ('﻿<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>t</title>' + than + "</channel></rss>").encode("utf-8")


def chi_tiet(hieu_luc: str = "15-01-2027") -> str:
    return f"""<html><body><table><tr><td>Số ký hiệu</td><td>12/2099/TT-BTC</td></tr>
<tr><td>Ngày có hiệu lực</td><td> {hieu_luc} </td></tr></table></body></html>"""


def trang_co_nut(cac) -> str:
    """Trang đầu có phân trang thật: nút `grvDocument` (dấu nháy mã hoá như trên cổng) và trường ẩn ASP.NET."""
    return trang_cong(cac, them='''<tr class="grid-pager"><td><a href="javascript:__doPostBack(&#39;ctrl$grvDocument&#39;,&#39;Page$2&#39;)">2</a></td></tr>
<tr class="grid-pager"><td><input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="a+b&amp;c" /></td></tr>''')


def van_ban_trang(so: int) -> tuple[str, str, str, int]:
    return (f"{so}/2099/TT-BCT", "27/11/2026", f"Văn bản thử trang {so}", 100 + so)

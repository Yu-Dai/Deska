"""產生模擬的信件樣本（開發用）。內容全部是虛構資料。
用法：python make_sample_mail.py 輸出資料夾
會寫出 mail_reply_demo.msg（Outlook 的回覆信）與 mail_report_demo.eml。
"""
import datetime
import email.message
import email.policy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import msgbuilder  # noqa: E402

# 照 Outlook（用 Word 編輯）寫信時產生的 HTML 寫的：WordSection、MsoNormal、清單段落、回覆的分隔線
REPLY_HTML = """<html xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">
<head><meta http-equiv=Content-Type content="text/html; charset=utf-8"><meta name=Generator content="Microsoft Word 15">
<style><!-- p.MsoNormal {margin:0cm; font-size:12.0pt;} --></style>
<!--[if gte mso 9]><xml><o:shapedefaults v:ext="edit" spidmax="1026" /></xml><![endif]--></head>
<body lang=ZH-TW link="#0563C1"><div class=WordSection1>
<p class=MsoNormal><span lang=EN-US>Hi </span>大華，<span lang=EN-US><o:p></o:p></span></p>
<p class=MsoNormal><span lang=EN-US><o:p>&nbsp;</o:p></span></p>
<p class=MsoNormal>量測結果如下，<b>全速時轉速偏低</b>，原因有兩個：<span lang=EN-US><o:p></o:p></span></p>
<p class=MsoListParagraph style='margin-left:24.0pt;text-indent:-24.0pt;mso-list:l0 level1 lfo1'><![if !supportLists]><span lang=EN-US style='font-family:Wingdings'><span style='mso-list:Ignore'>l<span style='font:7.0pt "Times New Roman"'>&nbsp; </span></span></span><![endif]>PWM 頻率設成 <span lang=EN-US>1 kHz</span>，規格要求 <span lang=EN-US>25 kHz<o:p></o:p></span></p>
<p class=MsoListParagraph style='margin-left:24.0pt;text-indent:-24.0pt;mso-list:l0 level1 lfo1'><![if !supportLists]><span lang=EN-US style='font-family:Wingdings'><span style='mso-list:Ignore'>l<span style='font:7.0pt "Times New Roman"'>&nbsp; </span></span></span><![endif]>最低占空比被限制在 <span lang=EN-US>20%<o:p></o:p></span></p>
<p class=MsoNormal><span lang=EN-US><o:p>&nbsp;</o:p></span></p>
<table class=MsoTableGrid border=1 cellspacing=0 cellpadding=0 style='border-collapse:collapse'>
<tr><td width=120><p class=MsoNormal>占空比</p></td><td width=120><p class=MsoNormal>轉速 <span lang=EN-US>(rpm)</span></p></td><td width=120><p class=MsoNormal>規格</p></td></tr>
<tr><td><p class=MsoNormal><span lang=EN-US>50%</span></p></td><td><p class=MsoNormal><span lang=EN-US>2400</span></p></td><td><p class=MsoNormal><span lang=EN-US>2500 &plusmn; 10%</span></p></td></tr>
<tr><td><p class=MsoNormal><span lang=EN-US>100%</span></p></td><td><p class=MsoNormal><span lang=EN-US>4300</span></p></td><td><p class=MsoNormal><span lang=EN-US>5000 &plusmn; 10%</span></p></td></tr>
</table>
<p class=MsoNormal><span lang=EN-US><o:p>&nbsp;</o:p></span></p>
<p class=MsoNormal>示波器畫面：<span lang=EN-US><o:p></o:p></span></p>
<p class=MsoNormal><span lang=EN-US><img width=640 height=360 id="圖片_x0020_1" src="cid:image001.png@01DC0001.A1B2C3D0"><o:p></o:p></span></p>
<p class=MsoNormal>修改方式請參考 <span lang=EN-US><a href="https://example.com/wiki/fan-pwm">PWM </a></span><a href="https://example.com/wiki/fan-pwm">設定說明</a>。<span lang=EN-US><o:p></o:p></span></p>
<p class=MsoNormal><span lang=EN-US><o:p>&nbsp;</o:p></span></p>
<p class=MsoNormal>王小明<span lang=EN-US><o:p></o:p></span></p>
<p class=MsoNormal><span lang=EN-US><img width=120 height=40 src="cid:image002.png@01DC0001.A1B2C3D0"><o:p></o:p></span></p>
<div style='border:none;border-top:solid #E1E1E1 1.0pt;padding:3.0pt 0cm 0cm 0cm'>
<p class=MsoNormal><b><span lang=EN-US>From:</span></b><span lang=EN-US> </span>陳大華<span lang=EN-US> &lt;hua@example.com&gt; <br><b>Sent:</b> Friday, December 18, 2026 3:05 PM<br><b>To:</b> </span>王小明<span lang=EN-US> &lt;ming@example.com&gt;<br><b>Cc:</b> </span>林小美<span lang=EN-US> &lt;mei@example.com&gt;<br><b>Subject:</b> </span>風扇全速時轉速不足<span lang=EN-US><o:p></o:p></span></p></div>
<p class=MsoNormal><span lang=EN-US><o:p>&nbsp;</o:p></span></p>
<p class=MsoNormal>小明，<span lang=EN-US><o:p></o:p></span></p>
<p class=MsoNormal>新板子的風扇開到全速只有 <span lang=EN-US>4300 rpm</span>，規格是 <span lang=EN-US>5000</span>。可以幫忙量一下 <span lang=EN-US>PWM </span>波形嗎？<span lang=EN-US><o:p></o:p></span></p>
</div></body></html>
"""

HEADERS = ("Received: from mail.example.com\r\nFrom: =?utf-8?b?546L5bCP5piO?= <ming@example.com>\r\n"
           "To: hua@example.com\r\nDate: Sun, 20 Dec 2026 14:32:00 +0800\r\n"
           "Subject: RE: fan speed\r\nMIME-Version: 1.0\r\n\r\n")


def reply_msg():
    original = dict(
        subject="風扇規格書更新", sender="供應商窗口", sender_address="sales@example.com",
        to=[("陳大華", "hua@example.com")], headers=HEADERS.replace("14:32:00", "09:10:00"),
        body="附上新版規格摘要。\r\n\r\n全速轉速：5000 rpm ± 10%\r\nPWM 頻率：25 kHz",
        attachments=[{"name": "spec-summary.txt", "data": "額定電壓 12 V\r\n額定電流 0.35 A\r\n".encode("utf-8")}])
    return msgbuilder.build_msg(
        subject="RE: 風扇全速時轉速不足", sender="王小明", sender_address="ming@example.com",
        to=[("陳大華", "hua@example.com")], cc=[("林小美", "mei@example.com")],
        sent=datetime.datetime(2026, 12, 20, 6, 32, tzinfo=datetime.timezone.utc), headers=HEADERS,
        body="Hi 大華，\r\n量測結果如下…", rtf=msgbuilder.encapsulate_html(REPLY_HTML),
        attachments=[
            {"name": "image001.png", "data": msgbuilder.png(640, 360), "mime": "image/png",
             "cid": "image001.png@01DC0001.A1B2C3D0", "hidden": True},
            {"name": "image002.png", "data": msgbuilder.png(120, 40, (200, 30, 30)), "mime": "image/png",
             "cid": "image002.png@01DC0001.A1B2C3D0", "hidden": True},
            {"name": "量測紀錄.csv", "data": "占空比,轉速,電流\n50%,2400,0.18\n100%,4300,0.33\n".encode("utf-8-sig")},
            {"name": "fw-patch.zip", "data": b"PK\x03\x04" + b"\x00" * 64},
            {"name": "風扇規格書更新", "message": original},
        ])


def report_eml():
    message = email.message.EmailMessage(policy=email.policy.SMTP)
    message["Subject"] = "溫控測試週報"
    message["From"] = "王小明 <ming@example.com>"
    message["To"] = "陳大華 <hua@example.com>, 林小美 <mei@example.com>"
    message["Date"] = "Mon, 21 Dec 2026 09:05:00 +0800"
    message["Message-ID"] = "<report-0001@example.com>"
    message.set_content("本週結果見 HTML 版本。")
    message.add_alternative(
        "<html><body><h2>本週結果</h2><p>高溫測試<b>通過</b>，細節：</p>"
        "<ol><li>85 度連續運轉 48 小時</li><li>風扇全速，轉速穩定</li></ol>"
        "<p><img src='cid:trend'></p>"
        "<table><tr><th>項目</th><th>結果</th></tr><tr><td>最高溫度</td><td>86.2</td></tr>"
        "<tr><td>最低轉速</td><td>4950</td></tr></table></body></html>", subtype="html")
    message.get_payload()[1].add_related(msgbuilder.png(480, 320, (30, 160, 90)), "image", "png", cid="<trend>")
    message.add_attachment("時間,溫度\n00:00,84.9\n12:00,86.2\n".encode("utf-8"), maintype="text", subtype="csv",
                           filename="溫度紀錄.csv")
    return message.as_bytes()


if __name__ == "__main__":
    folder = sys.argv[1]
    with open(os.path.join(folder, "mail_reply_demo.msg"), "wb") as handle:
        handle.write(reply_msg())
    with open(os.path.join(folder, "mail_report_demo.eml"), "wb") as handle:
        handle.write(report_eml())

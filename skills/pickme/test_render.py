import base64
import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
import urllib.request
from pathlib import Path

CHROME = os.environ.get("CHROME") or "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

HERE = Path(__file__).resolve().parent
RENDER = HERE / "render.py"
EXAMPLE = HERE / "example.json"
# 화면 문구 사전은 사전 밖으로 새어 나간 문구를 가리기 위해 검사에서 걷어낸다
I18N_RE = re.compile(r"var I18N =.*?\n  \};", re.S)
EN_EXAMPLE = HERE.parent.parent / "docs" / "demos" / "en" / "requester.json"

# 요청자 선택이 AI 권장과 다른 부분을 남겨 비교 열·다른 항목 링크·두 줄 배지가 모두 그려지는 자료
DIFF_PICKS = {"d1": {"c": "a"}, "d2": {"c": "x", "x": "이메일로 다시 받기"},
              "d3": {"c": "a"}, "d3r": {"c": "a"}}

PAYLOAD_RE = re.compile(
    r'<script type="application/json" id="apq-payload">(.*?)</script>', re.S)

CUSTOM_REQUESTER_RE = re.compile(
    r'custom\s*&&\s*requesterPick\s*&&\s*requesterPick\.c\s*===\s*"x"')

# 직접 입력 칸은 값 대신 E 표지만 두고, 값은 비교 행 아래 .anote 줄로 내려 적는다
CUSTOM_CELL_RE = re.compile(
    r'class:\s*"ctext",\s*text:\s*pick\.c\s*===\s*"x"\s*\?\s*"E"\s*:\s*optionNo\(part,\s*pick\.c\)')

ANOTE_RE = re.compile(
    r'class:\s*"anote"\s*\},\s*\[\s*\n\s*el\("span",\s*\{\s*text:\s*line\.head')

# 결정권자 칸의 모서리 아이콘이 part 마다 요청자 일치를 자기 색으로 보여 준다
CELL_MARK_CSS_RE = re.compile(
    r'\.cmark\.same,\s*\.cmark\.memo\s*\{[^}]*--muted[^}]*\}.*?'
    r'\.cmark\.diff\s*\{[^}]*--accent[^}]*\}', re.S)

PICK_MARK_RE = re.compile(
    r'function\s+pickMark\(rp,\s*mine,\s*memoed\)\s*\{\s*\n'
    r'\s*if\s*\(!rp\)\s*return\s+null;\s*\n'
    r'\s*if\s*\(!samePick\(rp,\s*mine\)\)\s*return\s*\{\s*cls:\s*"diff".*?\n'
    r'\s*if\s*\(memoed\)\s*return\s*\{\s*cls:\s*"memo".*?\n'
    r'\s*return\s*\{\s*cls:\s*"same"')

# 미리보기는 가로 스크롤 대신 줄바꿈해서 전부 보여 준다
SUMMARY_CSS_RE = re.compile(r'#apq-summary\s*\{([^}]*)\}')

# 완료 강조 애니메이션은 CSS 애니메이션이어야 이 규칙이 실제로 막는다
REDUCED_MOTION_RE = re.compile(
    r'@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{\s*\*\s*\{([^}]*)\}')

# C10: 글자를 투명하게 하고 그 뒤 실제 픽셀의 최악 대비를 잰다
PIXEL_CONTRAST_JS = """
window.__worstContrast = async function (b64, x, y, w, h, rgb) {
  const bm = await createImageBitmap(await (await fetch('data:image/png;base64,' + b64)).blob());
  const cv = new OffscreenCanvas(bm.width, bm.height);
  const cx = cv.getContext('2d');
  cx.drawImage(bm, 0, 0);
  const data = cx.getImageData(Math.max(0, x), Math.max(0, y), w, h).data;
  const lum = c => { const f = v => { v /= 255; return v <= .03928 ? v / 12.92 : Math.pow((v + .055) / 1.055, 2.4); };
    return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2]); };
  const cr = (a, b) => { const p = lum(a), q = lum(b); return (Math.max(p, q) + .05) / (Math.min(p, q) + .05); };
  let worst = 99;
  for (let i = 0; i < data.length; i += 4 * 37) {
    const c = [data[i], data[i + 1], data[i + 2]];
    const v = cr(rgb, c);
    if (v < worst) worst = v;
  }
  return worst;
};
"""

STYLE_RE = re.compile(r"<style>(.*?)</style>", re.S)
CSS_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
DECORATIVE_RE = re.compile(r"\.(?:chip|badge|rationale|cell|cmark|dot)(?![-\w])")
NONZERO_BORDER_RE = re.compile(r"(?:^|;)\s*border(?:-(?:top|right|bottom|left))?\s*:\s*([^;}]+)")
BASE_CONTROL_RE = re.compile(r"^(?:input|textarea)(?:\[[^\]]*\])*$|^\.custom-input$")
CONTROL_SUBJECT_RE = re.compile(r"^(?:input|textarea)(?![-\w])")
CONTROL_STATE_RE = re.compile(r":(?:focus|focus-visible|hover|checked|disabled|placeholder)(?![-\w])")
BACKGROUND_RE = re.compile(r"(?:^|;)\s*background(?:-color)?\s*:")

DECRYPT_JS = """
import { webcrypto as crypto } from "node:crypto";
const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const blob = JSON.parse(Buffer.concat(chunks).toString("utf8"));
const pin = process.argv[2];
const keyMaterial = await crypto.subtle.importKey("raw", new TextEncoder().encode(pin), "PBKDF2", false, ["deriveKey"]);
const key = await crypto.subtle.deriveKey(
  { name: "PBKDF2", salt: Buffer.from(blob.salt, "base64"), iterations: blob.iterations, hash: "SHA-256" },
  keyMaterial, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
const pt = await crypto.subtle.decrypt(
  { name: "AES-GCM", iv: Buffer.from(blob.iv, "base64") }, key, Buffer.from(blob.ct, "base64"));
process.stdout.write(Buffer.from(pt).toString("utf8"));
"""

REQUESTER_REPLY = """[DEMO-12 회원가입 개편 결정 요청자 선택] 2026-10-11
1. 소셜 로그인을 첫 화면에 두는가 - 소셜 로그인을 위에 둔다 [AI 권장과 같음]
   메모: 첫 화면에서 이탈이 많습니다
2. 약관 동의를 어느 화면에 모으는가 - 가입 화면 하나에 모은다 [AI 권장과 같음]
3. 가입 완료 문구와 실패 시 되돌리기 - 완료 문구: 가입을 마쳤어요 [AI 권장과 같음] / 실패 시 되돌리기: 남겨 두고 다시 시도하게 한다 [AI 권장과 같음]
전체 메모: 전체 메모입니다
선택 코드: apq|demo-signup-revamp|v1|requester|d1=b;d2=a;d3=a;d3r=b
"""

# phase 를 decider 로 바꾸기 전에 공유된 페이지가 보내는 형식
PO_REPLY = """[DEMO-12 회원가입 개편 결정 디자이너 선택] 2026-10-11
요청자 선택과 다른 선택: 1개
1. 소셜 로그인을 첫 화면에 두는가 - 이메일 가입만 둔다 [다름, 요청자: 소셜 로그인을 위에 둔다]
2. 약관 동의를 어느 화면에 모으는가 - 가입 화면 하나에 모은다 [요청자와 같음]
3. 가입 완료 문구와 실패 시 되돌리기 - 완료 문구: 가입을 마쳤어요 [요청자와 같음] / 실패 시 되돌리기: 남겨 두고 다시 시도하게 한다 [요청자와 같음]
   메모: 완료 문구는 이대로 갑니다
선택 코드: apq|demo-signup-revamp|v1|po|d1=a;d2=a;d3=a;d3r=b
"""

DECIDER_REPLY = PO_REPLY.replace("v1|po|", "v1|decider|")

CUSTOM_REPLY = """[DEMO-12 회원가입 개편 결정 요청자 선택] 2026-10-11
1. 소셜 로그인을 첫 화면에 두는가 - 소셜 로그인을 위에 둔다 [AI 권장과 같음]
2. 약관 동의를 어느 화면에 모으는가 - 이메일 주소로 다시 받기 [다름, AI 권장: 가입 화면 하나에 모은다]
3. 가입 완료 문구와 실패 시 되돌리기 - 완료 문구: 가입을 마쳤어요 [AI 권장과 같음] / 실패 시 되돌리기: 남겨 두고 다시 시도하게 한다 [AI 권장과 같음]
선택 코드: apq|demo-signup-revamp|v1|requester|d1=b;d2=x(이메일 주소로 다시 받기);d3=a;d3r=b
"""

# 메신저가 앞 공백을 지우고 엔티티로 돌려준 붙여 넣기
UNINDENTED_MEMO_REPLY = """[DEMO-12 회원가입 개편 결정 요청자 선택] 2026-10-11
1. 소셜 로그인을 첫 화면에 두는가 - 소셜 로그인을 위에 둔다 [AI 권장과 같음]
메모: 첫 항목 메모
2. 약관 동의를 어느 화면에 모으는가 - 가입 화면 하나에 모은다 [AI 권장과 같음]
3. 가입 완료 문구와 실패 시 되돌리기 - 완료 문구: 가입을 마쳤어요 [AI 권장과 같음] / 실패 시 되돌리기: 남겨 두고 다시 시도하게 한다 [AI 권장과 같음]
전체 메모: 전체 메모입니다
선택 코드: apq|demo-signup-revamp|v1|requester|d1=b;d2=a;d3=a;d3r=b
"""

ENTITY_REPLY = """[DEMO-12 회원가입 개편 결정 요청자 선택] 2026-10-11
1. 소셜 로그인을 첫 화면에 두는가 - 소셜 로그인을 위에 둔다 [AI 권장과 같음]
2. 약관 동의를 어느 화면에 모으는가 - 직접 입력 [AI 권장과 같음]
3. 가입 완료 문구와 실패 시 되돌리기 - 완료 문구: 가입을 마쳤어요 [AI 권장과 같음] / 실패 시 되돌리기: 남겨 두고 다시 시도하게 한다 [AI 권장과 같음]
선택 코드: apq|demo-signup-revamp|v1|requester|d1=b;d2=x(A &amp; B);d3=a;d3r=b
"""

# 엔티티 모양이 섞인 정상 입력. 메신저를 거치지 않은 로컬 답도 같은 apply 로 들어온다
AMPERSAND_URL_REPLY = """[DEMO-12 회원가입 개편 결정 요청자 선택] 2026-10-11
1. 소셜 로그인을 첫 화면에 두는가 - 소셜 로그인을 위에 둔다 [AI 권장과 같음]
  메모: https://x.example/p?a=1&not=2&para=3
2. 약관 동의를 어느 화면에 모으는가 - 직접 입력 [AI 권장과 같음]
3. 가입 완료 문구와 실패 시 되돌리기 - 완료 문구: 가입을 마쳤어요 [AI 권장과 같음] / 실패 시 되돌리기: 남겨 두고 다시 시도하게 한다 [AI 권장과 같음]
선택 코드: apq|demo-signup-revamp|v1|requester|d1=b;d2=x(https://x.example/p?a=1&region=eu);d3=a;d3r=b
"""

# 선택 코드 줄 뒤에 붙인 말은 마지막 항목의 메모가 아니다
TRAILING_TEXT_REPLY = """[DEMO-12 회원가입 개편 결정 요청자 선택] 2026-10-11
1. 소셜 로그인을 첫 화면에 두는가 - 소셜 로그인을 위에 둔다 [AI 권장과 같음]
2. 약관 동의를 어느 화면에 모으는가 - 가입 화면 하나에 모은다 [AI 권장과 같음]
3. 가입 완료 문구와 실패 시 되돌리기 - 완료 문구: 가입을 마쳤어요 [AI 권장과 같음] / 실패 시 되돌리기: 남겨 두고 다시 시도하게 한다 [AI 권장과 같음]
  메모: 진짜 메모
선택 코드: apq|demo-signup-revamp|v1|requester|d1=b;d2=a;d3=a;d3r=b
메모: 급해요 확인 부탁
"""

# 영어 페이지가 내는 복사 텍스트. render.py 의 머리말 정규식이 두 언어를 모두 받아야 한다
EN_REPLY = """[DEMO-12 signup revamp decisions requester pick] 2026-10-11
1. Should social login sit on the first screen - Put social login first [Same as the AI recommendation]
   Memo: keep it above the fold
2. Which screen collects the consent items - Ask for the email again [Different, AI recommendation: Collect them on the signup screen]
3. Wording when signup finishes, and what a failure rolls back - Finish wording: You are all set [Same as the AI recommendation] / Failure rollback: Keep it and let the person retry [Same as the AI recommendation]
Overall memo: Ship it this week
Selection code: apq|demo-signup-revamp|v1|requester|d1=b;d2=x(Ask for the email again);d3=a;d3r=b
"""


def run_render(*args):
    return subprocess.run([sys.executable, str(RENDER), *args],
                          capture_output=True, text=True)


def payload_of(html_path):
    text = Path(html_path).read_text(encoding="utf-8")
    match = PAYLOAD_RE.search(text)
    if not match:
        raise AssertionError("payload script not found in %s" % html_path)
    return json.loads(match.group(1)), text


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write(self, name, text):
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_requester_phase_marker(self):
        out = self.tmp / "requester.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("phase=requester", proc.stdout)
        self.assertNotIn("pin:", proc.stdout)
        payload, text = payload_of(out)
        self.assertIs(payload["locked"], False)
        self.assertEqual(payload["phase"], "requester")
        self.assertIn("소셜 로그인을 첫 화면에 두는가", text)
        self.assertIn("<title>DEMO-12 회원가입 개편 결정</title>", text)
        self.assertIn('"requester"', text)

    def test_decider_phase_marker(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["requester_picks"] = {"d1": {"c": "a"}, "d2": {"c": "x", "x": "입력칸 아래"}}
        data["requester_memos"] = {"d1": "메모"}
        path = self.write("with-picks.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "decider.html"
        proc = run_render("render", str(path), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("phase=decider", proc.stdout)
        payload, text = payload_of(out)
        self.assertEqual(payload["phase"], "decider")
        self.assertIn('tf("requesterDiffSummary"', text)

    def test_skip_requester_renders_decider_phase(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["skip_requester"] = True
        path = self.write("skip-requester.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "skip.html"
        proc = run_render("render", str(path), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("phase=decider", proc.stdout)
        payload, text = payload_of(out)
        self.assertEqual(payload["phase"], "decider")
        self.assertNotIn("requester_picks", payload["data"])

    def test_decider_page_keeps_requester_picks_as_reference_only(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["requester_picks"] = {"d1": {"c": "a"}, "d2": {"c": "x", "x": "입력칸 아래"}}
        path = self.write("with-picks.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "decider.html"
        proc = run_render("render", str(path), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        # 요청자 선택은 배지·비교 표시용 자료로만 남고, 결정권자 선택 상태를 미리 채우는 데 쓰이지 않는다
        self.assertEqual(payload["data"]["requester_picks"],
                         {"d1": {"c": "a"}, "d2": {"c": "x", "x": "입력칸 아래"}})
        self.assertNotIn("state.picks[id] = { c: p.c }", text)

    def test_custom_pick_reaches_the_decider_page(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["requester_picks"] = {"d2": {"c": "x", "x": "2026-10-14"}}
        path = self.write("custom-pick.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "custom.html"
        proc = run_render("render", str(path), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        self.assertEqual(payload["data"]["requester_picks"]["d2"], {"c": "x", "x": "2026-10-14"})
        self.assertRegex(text, CUSTOM_REQUESTER_RE,
                         "custom option must carry the requester badge branch")
        self.assertIn('t("requesterInputPrefix")', text)

    def test_custom_cell_keeps_a_marker_and_the_value_moves_to_a_note_line(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["requester_picks"] = {"d2": {"c": "x", "x": "2026-10-14 출시"}}
        path = self.write("custom-note.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "custom-note.html"
        proc = run_render("render", str(path), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        self.assertEqual(payload["data"]["requester_picks"]["d2"], {"c": "x", "x": "2026-10-14 출시"})
        self.assertRegex(text, CUSTOM_CELL_RE,
                         "custom cell must show the fixed mark instead of the value")
        self.assertRegex(text, ANOTE_RE,
                         "custom values must be repeated in a note line under the approval rows")
        self.assertIn('var head = tf("customNoteHead", { label: col.label });', text)
        self.assertIn('if (multi) head += " · " + (part.label || part.id);', text)
        self.assertIn('cols.push({ label: t("colRequester"), pick: rp });', text)
        self.assertIn('cols.push({ label: t("colMyPick"), pick: mine });', text)
        # 메모 줄은 .cside 밖 카드 본문 폭에 놓인다
        self.assertIn('var anotes = el("div", { class: "anotes", hidden: true });', text)
        self.assertIn("entry.anotes.hidden = !lines.length;", text)
        self.assertIn(".anote {", text)

    def test_decider_cell_marks_requester_agreement_per_part(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["requester_picks"] = {"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}}
        path = self.write("match-color.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "match-color.html"
        proc = run_render("render", str(path), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        self.assertEqual(payload["phase"], "decider")
        self.assertRegex(text, CELL_MARK_CSS_RE,
                         "each agreement state needs its own corner-icon color class")
        self.assertRegex(text, PICK_MARK_RE,
                         "the cell mark must be chosen from samePick and the decision memo")
        self.assertIn('var memoed = !!(state.memos[dec.id] && String(state.memos[dec.id]).trim());', text)
        self.assertIn('class: mark ? "acol marked" : "acol"', text)
        # 상태 색은 칸 자체에 붙어야 한다. 래퍼에만 붙으면 칸 색은 늘 같게 남는다
        self.assertIn("cell.classList.add(mark.cls);", text)
        self.assertIn("function markBadge(mark) {", text)
        self.assertIn("return markIcon(mark.cls, mark.title);", text)
        # 글자 기호(✓ ✎ ≠) 대신 원 안 SVG 아이콘을 쓴다
        self.assertNotIn("glyph:", text)
        self.assertIn(".cmark {", text)
        # 아이콘은 .cell 안 모서리에 붙는다
        self.assertIn(".cell .cmark { position: absolute;", text)
        self.assertIn(".acol.marked { position: relative; }", text)
        # 범례는 결정권자 단계에서만 기호 뜻을 한 줄 더한다
        self.assertIn('[["same", t("markLegendSame")], ["memo", t("markLegendMemo")], ["diff", t("markLegendDiff")]]', text)
        self.assertIn('if (phase === "decider" && requesterPicks) {\n      var markLegend', text)
        # 결정 단위 칩은 part 가 둘 이상일 때 다른 part 수를 함께 적는다
        self.assertIn('text: t("diffChip") + (multi ? " " + diffCount : "")', text)

    def test_locked_page_hides_plaintext(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        out = self.tmp / "locked.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out), "--pin")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        pin_line = [line for line in proc.stdout.splitlines() if line.startswith("pin: ")]
        self.assertEqual(len(pin_line), 1, proc.stdout)
        pin = pin_line[0][len("pin: "):]
        self.assertRegex(pin, r"^[0-9]{4}$")

        payload, text = payload_of(out)
        self.assertIs(payload["locked"], True)
        self.assertNotIn("data", payload)
        self.assertIn("salt", payload)
        self.assertIn("iv", payload)
        self.assertIn("ct", payload)
        self.assertIn("<title>디자이너 결정 요청</title>", text)
        # 잠긴 페이지의 잠금 화면은 복호화 전에 그려지므로 역할이 payload 로 실려 와야 한다
        self.assertEqual(payload["title"], "디자이너 결정 요청")

        secrets = [data["meta"]["title"]]
        secrets.extend(data["meta"]["intro"])
        for decision in data["decisions"]:
            secrets.append(decision["title"])
            secrets.append(decision["question"])
            secrets.extend(decision.get("background") or [])
            for part in decision["parts"]:
                secrets.extend(opt["label"] for opt in part["options"])
        for secret in secrets:
            self.assertNotIn(secret, text, "plaintext leaked: %s" % secret[:40])

    def test_pin_value_is_used(self):
        out = self.tmp / "locked.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out), "--pin", "--pin-value", "0421")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("pin: 0421", proc.stdout)

    def test_pin_value_must_be_four_digits(self):
        out = self.tmp / "locked.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out), "--pin", "--pin-value", "42")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("error:", proc.stderr)

    def test_decider_role_shapes_the_page_text(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["meta"].pop("title")
        data["meta"]["decider_role"] = "디자이너"
        data["meta"]["decider"] = "하윤"
        data["requester_picks"] = {"d1": {"c": "a"}}
        path = self.write("designer.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "designer.html"
        proc = run_render("render", str(path), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        self.assertEqual(payload["phase"], "decider")
        self.assertIn("<title>디자이너 결정 요청</title>", text)
        self.assertIn('tf("docTitle", { role: role })', text)
        self.assertIn("role + ' ' + deciderName(meta)", text)
        self.assertIn('tf("headerDecider", { title: meta.title || "", role: role, created: meta.created || "" })', text)
        self.assertIn('(requesterPicks ? [t("colRequester"), t("colAi"), role] : [t("colAi"), role])', text)
        self.assertIn('[tf("stepDeciderPick", { role: role }), t("stepHandoff")]', text)
        self.assertIn('text: tf("stepDeciderPick", { role: role })', text)
        # 화면 문구는 결정권자 역할로만 만들어지므로 "PO" 가 남지 않는다
        self.assertNotIn('" PO 선택] "', text)
        self.assertNotIn('"PO " + meta.po', text)
        self.assertNotIn("[PO ", text)
        self.assertNotIn("PO 선택", text)

    def test_legacy_meta_po_renders_as_the_po_role(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        meta = data["meta"]
        meta.pop("title")
        meta.pop("decider_role")
        meta.pop("decider")
        meta["po"] = "하윤"
        path = self.write("legacy.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "legacy.html"
        proc = run_render("render", str(path), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        _, text = payload_of(out)
        self.assertIn("<title>PO 결정 요청</title>", text)

    def test_locked_page_title_carries_the_role(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["meta"]["decider_role"] = "디자이너"
        data["meta"]["decider"] = "하윤"
        path = self.write("designer.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "designer-locked.html"
        proc = run_render("render", str(path), "--out", str(out), "--pin-value", "1234")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        self.assertIn("<title>디자이너 결정 요청</title>", text)
        self.assertEqual(payload["title"], "디자이너 결정 요청")
        # 잠금 화면도 같은 제목을 쓴다
        self.assertIn('el("h1", { text: blob.title || t("lockTitleFallback") })', text)

    def test_english_page_keeps_every_screen_string_in_the_dictionary(self):
        out = self.tmp / "en.html"
        proc = run_render("render", str(EN_EXAMPLE), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        self.assertEqual(payload["lang"], "en")
        self.assertIn('<html lang="en">', text)
        # 사전과 payload 를 걷어낸 나머지에 한국어가 남아 있으면 문구가 사전 밖에 있는 것이다
        rest = I18N_RE.sub("", PAYLOAD_RE.sub("", text))
        rest = re.sub(r"<style>.*?</style>", "", rest, flags=re.S)
        rest = re.sub(r"/\*.*?\*/", "", rest, flags=re.S)
        rest = re.sub(r"^\s*//.*$", "", rest, flags=re.M)
        korean = [line.strip() for line in rest.splitlines()
                  if any("가" <= char <= "힣" for char in line)]
        self.assertEqual(korean, [], "화면 문구가 사전 밖에 남아 있다")

    def test_language_reaches_the_locked_page_too(self):
        data = json.loads(EN_EXAMPLE.read_text(encoding="utf-8"))
        path = self.write("en-locked.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "en-locked.html"
        proc = run_render("render", str(path), "--out", str(out), "--pin-value", "1234")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        self.assertEqual(payload["lang"], "en")
        self.assertEqual(payload["title"], "Decision request for Designer")
        self.assertIn("<title>Decision request for Designer</title>", text)

    def test_korean_page_keeps_the_default_role_and_title(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["meta"].pop("title")
        data["meta"].pop("decider_role")
        data["meta"].pop("decider")
        path = self.write("default-role.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "default-role.html"
        proc = run_render("render", str(path), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        self.assertEqual(payload["lang"], "ko")
        self.assertIn("<title>결정권자 결정 요청</title>", text)

    def test_origin_doc_and_origin_label_reach_the_chip(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["decisions"][0]["origin"] = "doc"
        data["decisions"][0]["origin_label"] = "디자인 명세"
        path = self.write("doc-origin.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "doc-origin.html"
        proc = run_render("render", str(path), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        self.assertEqual(payload["data"]["decisions"][0]["origin_label"], "디자인 명세")
        self.assertIn("디자인 명세", text)
        anchor = text.index('var origin = dec.origin === "jira"')
        self.assertIn('dec.origin === "doc" ? t("originDoc")', text[anchor:text.index("\n", anchor)])
        self.assertIn('text: dec.origin_label || origin', text[anchor:text.index("\n", anchor) + 200])

    def test_copy_blocks_reach_the_page(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["decisions"][0]["copy_blocks"] = [
            {"label": "요청 글 초안", "text": "첫 줄입니다\n둘째 줄입니다"},
        ]
        path = self.write("with-copy-blocks.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "copy.html"
        proc = run_render("render", str(path), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        blocks = payload["data"]["decisions"][0]["copy_blocks"]
        self.assertEqual(blocks[0]["label"], "요청 글 초안")
        self.assertEqual(blocks[0]["text"], "첫 줄입니다\n둘째 줄입니다")
        self.assertIn("요청 글 초안", text)

    def test_copy_flow_keeps_one_copy_button_in_the_action_bar(self):
        out = self.tmp / "copy-flow.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        _, text = payload_of(out)
        # "결과 복사" 버튼은 하단 고정 바 하나뿐이다. 요약 절의 인라인 버튼은 없앴다
        self.assertEqual(len(re.findall(r'text:\s*t\("copyResult"\)', text)), 1)
        self.assertIn('var abBtn = el("button", { type: "button", class: "btn", text: t("copyResult") });', text)
        self.assertNotIn('class: "actions"', text)
        self.assertNotIn("copyBtn", text)

        # 미리보기는 줄바꿈해서 전부 보이고, 위에 라벨이 붙는다
        match = SUMMARY_CSS_RE.search(text)
        self.assertIsNotNone(match, "#apq-summary rule not found")
        css = match.group(1)
        self.assertIn("white-space: pre-wrap", css)
        self.assertIn("overflow-wrap: anywhere", css)
        self.assertNotIn("overflow-x", css)
        self.assertIn('el("div", { class: "part-label", text: t("copyTargetHead") })', text)

    def test_action_bar_reports_the_completion_state(self):
        out = self.tmp / "copy-flow.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        _, text = payload_of(out)
        self.assertIn('abCount.textContent = complete ? t(submitMode ? "completeBarSubmit" : "completeBar") : tf("progressSelected", { total: total, done: done });', text)
        self.assertIn('abCount.classList.toggle("ready", complete);', text)
        self.assertIn(".ab-count.ready {", text)
        ready = re.search(r'\.ab-count\.ready\s*\{([^}]*)\}', text)
        self.assertIn("var(--accent-ink)", ready.group(1), "완료 문구는 강조 글자 토큰으로 표시한다")
        # 전송 버튼이 있는 요청자 페이지에서는 복사 버튼이 주 버튼이 되지 않는다
        self.assertIn('if (!submitMode) {\n      abBtn.className = "btn primary";', text)
        # 다 골랐다는 성공 알림은 결과 띠로 옮겼다. 여기서 토스트를 띄우지 않는다
        self.assertNotIn("completeSeen", text)
        self.assertNotIn('toast(t(submitMode ? "toastAllPickedSubmit" : "toastAllPicked"));', text)
        motion = REDUCED_MOTION_RE.search(text)
        self.assertIsNotNone(motion, "prefers-reduced-motion rule not found")
        self.assertIn("animation: none !important", motion.group(1))

    def test_copy_success_moves_to_the_result_band(self):
        out = self.tmp / "copy-flow.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        self.assertEqual(payload["phase"], "requester")
        # 결정자 복사와 파일로 받은 요청자 복사는 토스트 대신 결과 띠·탭 제목·아래 줄을 바꾼다
        self.assertIn('if (phase === "decider" || pasteMode) { markCopied(); return; }', text)
        self.assertIn('document.title = t("tabCopied") + " · " + baseTitle;', text)
        self.assertIn('setBtnLabel(abBtn, t("copyAgain"));', text)
        self.assertIn('abCount.textContent = tf("doneCopiedBar", { n: parts.length, time: time });', text)
        # 요청자 쪽 복사는 띠 없이 버튼 글자만 잠깐 바뀐다
        self.assertIn('setBtnLabel(abBtn, t("copied"));', text)
        self.assertIn('abRevert = setTimeout(function () { setBtnLabel(abBtn, t("copyResult")); }, 2000);', text)
        # 실패 토스트는 남긴다
        self.assertIn('toast(t("toastCopyManual"));', text)

    def test_unselected_primary_moves_to_the_first_unpicked(self):
        out = self.tmp / "guard.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out),
                          "--submit-url", "http://127.0.0.1:8123/tok/submit")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        _, text = payload_of(out)

        # 미선택이 남은 채로 주 버튼을 누르면 흔들지 않고 첫 미선택 항목으로 이동한다
        self.assertIn('if (unselectedCount() > 0) { guideToUnselected(); return; }', text)
        self.assertEqual(text.count('if (unselectedCount() > 0) { guideToUnselected(); return; }'), 2)
        self.assertIn("cursor = -1;\n      gotoUnselected();", text)
        self.assertIn("guardHighlight = true;\n      markUnselectedParts();", text)
        self.assertIn("setCurrent(index, true);", text)
        # 기존 확인 단계(그대로 보내기·복사)는 없앴다
        self.assertNotIn("openGuard", text)
        self.assertNotIn("showUnpicked", text)
        self.assertNotIn("sendAnyway", text)
        self.assertNotIn(".actionbar.shake", text)
        self.assertNotIn("pinshake", text)

        # 버튼 핸들러는 확인 단계를 거치지 않고 바로 동작을 부른다
        self.assertIn('abBtn.addEventListener("click", function () { copyText(); });', text)
        self.assertIn('if (abSubmit) abSubmit.addEventListener("click", function () { submitReply(); });', text)

        # 미선택 항목에만 경고 테두리를 켠다
        self.assertIn('var guardHighlight = false;', text)
        self.assertIn('ui[x.part.id].anchor.classList.toggle("unsel", guardHighlight && !state.picks[x.part.id]);', text)
        self.assertIn("markUnselectedParts();", text)
        unsel_css = re.search(r'\.part\.unsel\s*\{([^}]*)\}', text)
        self.assertIsNotNone(unsel_css, ".part.unsel rule not found")
        self.assertIn("2px solid var(--req)", unsel_css.group(1))
        self.assertIn("outline-offset: 4px", unsel_css.group(1))

        # 미선택 수는 아래 줄에 경고로 남는다
        self.assertIn('abWarn.textContent = unselected > 0 ? tf("unselectedShort", { n: unselected }) : "";', text)

    def test_submit_url_reaches_the_payload_and_the_bar(self):
        out = self.tmp / "local.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out),
                          "--submit-url", "http://127.0.0.1:8123/tok/submit")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        self.assertEqual(payload["submit_url"], "http://127.0.0.1:8123/tok/submit")
        # 주 버튼이 전송이 되어도 복사 버튼은 하나 남아 폴백으로 쓰인다
        self.assertEqual(len(re.findall(r'text:\s*t\("copyResult"\)', text)), 1)
        self.assertEqual(len(re.findall(r'text:\s*t\("submitButton"\)', text)), 1)
        self.assertIn('class: "btn primary", text: t("submitButton")', text)
        self.assertIn("fetch(submitUrl, {", text)
        self.assertIn('headers: { "Content-Type": "text/plain" }', text)
        self.assertIn('body: buildText(),', text)
        self.assertIn('toast(t("toastSubmitFailed"));', text)
        # 서버가 받았다고 답한 뒤에만 결과 띠·탭 제목·아래 줄이 바뀐다
        self.assertIn("function completeSubmit() {", text)
        self.assertIn('document.title = t("tabSent") + " · " + baseTitle;', text)
        self.assertIn('tf("doneSubmittedBar", { time: time })', text)
        self.assertIn("abSubmit.disabled = true;", text)
        self.assertIn("abBtn.disabled = true;", text)

    def test_submit_mode_guidance_points_at_the_submit_button(self):
        out = self.tmp / "local.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out),
                          "--submit-url", "http://127.0.0.1:8123/tok/submit")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        _, text = payload_of(out)
        for key in ("footNote", "completeBar"):
            self.assertIn('t(submitMode ? "%sSubmit" : "%s")' % (key, key), text)
            # 두 언어 모두 전송 버튼 이름을 안내하고 복사를 말하지 않는다
            for lang, button in (("ko", "요청자 확인"), ("en", "Confirm as requester")):
                found = re.findall(r'"%sSubmit": "([^"]*)"' % key, text)
                self.assertEqual(len(found), 2, key)
                line = found[0] if lang == "ko" else found[1]
                self.assertIn(button, line)
                self.assertNotIn("복사" if lang == "ko" else "Copy", line)

    def test_submit_url_is_absent_without_the_flag(self):
        out = self.tmp / "plain.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, text = payload_of(out)
        # 버튼은 submitMode 일 때만 만들어진다. 페이지 소스가 아니라 payload 가 기준이다
        self.assertNotIn("submit_url", payload)
        self.assertIn('var submitMode = phase === "requester" && (!!submitUrl || remoteMode);', text)
        self.assertIn('payload.submit_url === "string" ? payload.submit_url : ""', text)

    def test_submit_url_with_pin_is_refused(self):
        out = self.tmp / "locked.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out), "--pin",
                          "--submit-url", "http://127.0.0.1:8123/tok/submit")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("cannot be combined with --pin", proc.stderr)

    def test_paste_render_is_an_unlocked_requester_page(self):
        out = self.tmp / "page-requester-remote.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out), "--paste")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("pin:", proc.stdout)
        payload, text = payload_of(out)
        self.assertIs(payload["locked"], False)
        self.assertIs(payload["paste"], True)
        self.assertEqual(payload["phase"], "requester")
        self.assertIn("data", payload)
        self.assertNotIn("salt", payload)

    def test_paste_cannot_be_combined_with_the_other_modes(self):
        for flags in (["--pin"], ["--pin-value", "1234"], ["--remote"],
                      ["--submit-url", "http://127.0.0.1:8123/tok/submit"]):
            with self.subTest(flags=flags):
                proc = run_render("render", str(EXAMPLE), "--out", str(self.tmp / "paste.html"),
                                  "--paste", *flags)
                self.assertEqual(proc.returncode, 2, proc.stdout)
                self.assertIn("--paste cannot be combined with", proc.stderr)

    def test_paste_refuses_data_with_skip_requester(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["skip_requester"] = True
        path = self.write("skip-requester.json", json.dumps(data, ensure_ascii=False))
        proc = run_render("render", str(path), "--out", str(self.tmp / "paste.html"), "--paste")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("skip_requester", proc.stderr)
        self.assertFalse((self.tmp / "paste.html").exists())

    def test_paste_refuses_data_already_in_the_decider_phase(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["requester_picks"] = {"d1": {"c": "a"}}
        path = self.write("with-picks.json", json.dumps(data, ensure_ascii=False))
        proc = run_render("render", str(path), "--out", str(self.tmp / "paste.html"), "--paste")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("requester phase", proc.stderr)
        self.assertFalse((self.tmp / "paste.html").exists())

    def test_requester_draft_keeps_requester_phase(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["requester_draft"] = {"picks": {"d1": {"c": "a"}}, "memos": {}, "note": "초안 메모"}
        path = self.write("with-draft.json", json.dumps(data, ensure_ascii=False))
        out = self.tmp / "draft.html"
        proc = run_render("render", str(path), "--out", str(out))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("phase=requester", proc.stdout)
        payload, text = payload_of(out)
        self.assertEqual(payload["phase"], "requester")
        self.assertNotIn("requester_picks", payload["data"])
        self.assertEqual(payload["data"]["requester_draft"]["picks"]["d1"], {"c": "a"})

    def test_lock_roundtrip(self):
        out = self.tmp / "locked.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(out), "--pin", "--pin-value", "1234")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload, _ = payload_of(out)
        blob = {k: payload[k] for k in ("salt", "iv", "ct", "iterations")}

        script = self.write("decrypt.mjs", DECRYPT_JS)
        body = json.dumps(blob)
        good = subprocess.run(["node", str(script), "1234"], input=body,
                              capture_output=True, text=True)
        self.assertEqual(good.returncode, 0, good.stderr)
        original = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(good.stdout), original)

        bad = subprocess.run(["node", str(script), "0000"], input=body,
                             capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)


class TemplateRuleTests(unittest.TestCase):
    def setUp(self):
        self.text = (HERE / "template.html").read_text(encoding="utf-8")
        style = STYLE_RE.search(self.text)
        self.assertIsNotNone(style, "template <style> not found")
        self.css = re.sub(r"/\*.*?\*/", "", style.group(1), flags=re.S)

    def rules(self):
        return [(selector.strip(), body.strip()) for selector, body in CSS_RULE_RE.findall(self.css)]

    def test_status_tokens_stay_out_of_decorative_parts(self):
        for selector, body in self.rules():
            if not DECORATIVE_RE.search(selector):
                continue
            for token in ("--ai", "--stamp", "--req"):
                self.assertNotIn("var(%s)" % token, body,
                                 "%s 색이 장식 부품에 쓰였다: %s" % (token, selector))

    def test_borders_only_on_the_two_fixed_bars(self):
        for selector, body in self.rules():
            for value in NONZERO_BORDER_RE.findall(body):
                value = value.strip()
                if value == "none" or value.startswith("0"):
                    continue
                self.assertTrue(".actionbar" in selector or ".mobilebar" in selector,
                                "테두리는 고정 줄에만 남긴다: %s { %s }" % (selector, value))

    def test_input_and_textarea_rules_declare_a_border(self):
        checked = 0
        for selector, body in self.rules():
            for part in selector.split(","):
                part = part.strip()
                subject = re.split(r"\s+|[>+~]", part)[-1]
                subject = CONTROL_STATE_RE.sub("", subject)
                if not (CONTROL_SUBJECT_RE.match(subject) or subject.startswith(".custom-input")):
                    continue
                if not (BACKGROUND_RE.search(body) or BASE_CONTROL_RE.match(part)):
                    continue
                checked += 1
                self.assertRegex(body, r"(?:^|;)\s*border\s*:",
                                 "input/textarea 규칙에 border 선언이 없다: %s" % part)
        self.assertGreater(checked, 0, "input/textarea 규칙을 찾지 못했다")

    def test_banned_keyframes_are_gone(self):
        for name in ("pinshake", "apqflash", "abpulse", "stamppop"):
            self.assertNotIn(name, self.text)

    def test_pretendard_is_the_body_font(self):
        self.assertIn("https://cdn.jsdelivr.net/npm/pretendard@1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css", self.text)
        self.assertRegex(self.css, r'--font-body:\s*"Pretendard Variable"')
        self.assertNotIn("IBM Plex", self.text)

    def test_completion_paths_are_wired(self):
        for needle in (
            "function completeSubmit() {",
            "function markCopied() {",
            "function markStale() {",
            'document.title = t("tabSent") + " · " + baseTitle;',
            'document.title = t("tabCopied") + " · " + baseTitle;',
            "child.inert = true;",
            'root.classList.add("is-done");',
            'showBanner("no", t("doneStale"), "");',
            'setFavicon("ok");',
        ):
            self.assertIn(needle, self.text)

    def test_keyboard_dispatch_follows_the_rule_sheet(self):
        for needle in (
            "event.isComposing",
            "event.keyCode === 229",
            'event.code === "KeyK"',
            'event.code === "KeyJ"',
            "/^Digit([0-9])$/",
            'event.code === "KeyN"',
            'event.code === "Escape"',
            'event.code === "Slash" && event.shiftKey',
            "function setCurrent(index, scroll) {",
            "function toggleKeysheet(force) {",
        ):
            self.assertIn(needle, self.text)
        # 여러 부분짜리 결정은 part 단위로 움직인다
        self.assertIn("units.push({ part: x.part, dec: x.dec, anchor: entry.anchor, radios: entry.radios, custom: entry.custom });", self.text)

    def test_touch_devices_keep_the_option_numbers(self):
        touch = re.search(r"@media \(hover: none\)\s*\{([^}]*)\}", self.css)
        self.assertIsNotNone(touch, "(hover: none) rule not found")
        self.assertIn(".ab-keys, .btn .kbds { display: none !important;", touch.group(1))
        self.assertNotIn(".key", touch.group(1))

    def test_hover_rules_sit_inside_hover_media(self):
        remaining = []
        index = 0
        pattern = re.compile(r"@media\s*\(hover\s*:\s*hover\)\s*\{")
        while index < len(self.css):
            match = pattern.match(self.css, index)
            if not match:
                remaining.append(self.css[index])
                index += 1
                continue
            depth = 0
            cursor = match.end() - 1
            while cursor < len(self.css):
                if self.css[cursor] == "{":
                    depth += 1
                elif self.css[cursor] == "}":
                    depth -= 1
                    if depth == 0:
                        cursor += 1
                        break
                cursor += 1
            index = cursor
        self.assertNotIn(":hover", "".join(remaining),
                         "B3: 모든 :hover 규칙은 (hover:hover) 안에 있어야 한다")

    def test_lock_screen_has_a_dynamic_viewport_height(self):
        rule = re.search(r"\.lock \{([^}]*)\}", self.css)
        self.assertIsNotNone(rule, ".lock rule not found")
        body = rule.group(1)
        self.assertIn("min-height: 100vh", body, "B6: 폴백 줄")
        self.assertIn("min-height: 100dvh", body, "B6: dvh 줄")
        self.assertLess(body.index("min-height: 100vh"), body.index("min-height: 100dvh"),
                        "B6: 폴백이 먼저 온다")

    def test_key_list_window_scrolls_inside_a_short_screen(self):
        rule = re.search(r"\.keysheet-in \{([^}]*)\}", self.css)
        self.assertIsNotNone(rule, ".keysheet-in rule not found")
        body = rule.group(1)
        self.assertIn("max-height: calc(100dvh - 32px)", body, "B7: 창 높이 상한")
        self.assertIn("overflow-y: auto", body, "B7: 창 안 스크롤")

    def test_glass_tokens_match_the_shared_sheet(self):
        root = re.search(r":root\{([^}]*)\}", self.css)
        self.assertIsNotNone(root, ":root token block not found")
        tokens = dict(re.findall(r"(--[a-z0-9-]+):([^;]+);", root.group(1)))
        for name, value in (
            ("--bg", "#EDF1F7"), ("--glow-1", "#5C9CFF"), ("--glow-2", "#B9D4FF"), ("--glow-3", "#2B74E6"),
            ("--ink", "#191F28"), ("--body", "#333D4B"), ("--muted", "#4E5968"),
            ("--accent", "#191F28"), ("--accent-ink", "#191F28"), ("--accent-fill", "#191F28"),
            ("--accent-soft", "rgba(25,31,40,.08)"),
            ("--req", "#A63F00"), ("--err", "#B00E28"), ("--ok", "#0A7F5A"),
            ("--dot-done", "#10B981"), ("--dot-now", "#F59E0B"), ("--dot-side", "#8B5CF6"),
            ("--dot-blocked", "#EF4444"),
            ("--glass-hi", "rgba(255,255,255,.72)"), ("--glass-lo", "rgba(255,255,255,.50)"),
            ("--part-hi", "rgba(255,255,255,.66)"), ("--part-lo", "rgba(255,255,255,.30)"),
            ("--hover-hi", "rgba(255,255,255,.86)"), ("--hover-lo", "rgba(255,255,255,.56)"),
            ("--sel-hi", "rgba(255,255,255,.98)"), ("--sel-lo", "rgba(255,255,255,.86)"),
            ("--now-hi", "rgba(255,255,255,.82)"), ("--now-lo", "rgba(255,255,255,.62)"),
            ("--pri-hi", "rgba(51,61,75,.96)"), ("--pri-lo", "rgba(25,31,40,.96)"),
            ("--on-pri", "#FFFFFF"),
            ("--edge", "rgba(255,255,255,.8)"), ("--edge-top", "#FFFFFF"),
            ("--line", "rgba(25,31,40,.12)"),
            ("--shadow", "0 20px 50px rgba(25,31,40,.10)"),
            ("--part-shadow", "0 2px 10px rgba(25,31,40,.06)"),
            ("--sel-shadow", "0 12px 28px rgba(25,31,40,.16)"),
            ("--now-shadow", "0 28px 60px rgba(25,31,40,.18)"),
            ("--pri-shadow", "0 8px 22px rgba(25,31,40,.22)"),
            ("--kbd-line", "rgba(25,31,40,.14)"), ("--tint", "rgba(255,255,255,0)"),
            ("--bar-tint", "rgba(255,255,255,.35)"), ("--blur", "22px"),
        ):
            self.assertEqual(tokens.get(name), value, "라이트 토큰 %s" % name)
        dark = re.search(r':root\[data-theme="dark"\]\{([^}]*)\}', self.css)
        self.assertIsNotNone(dark, "dark token block not found")
        dark_tokens = dict(re.findall(r"(--[a-z0-9-]+):([^;]+);", dark.group(1)))
        for name, value in (
            ("--bg", "#0A0D14"), ("--glow-1", "#1D56C4"), ("--glow-2", "#0F2A5E"), ("--glow-3", "#3C82F0"),
            ("--ink", "#FFFFFF"), ("--body", "#C9CDD4"), ("--muted", "#A3A8B2"),
            ("--accent", "#FFFFFF"), ("--accent-ink", "#FFFFFF"), ("--accent-fill", "#FFFFFF"),
            ("--accent-soft", "rgba(255,255,255,.1)"),
            ("--req", "#FFBB2F"), ("--err", "#FF8A94"), ("--ok", "#4ADE9F"),
            ("--dot-done", "#34D399"), ("--dot-now", "#FBBF24"), ("--dot-side", "#A78BFA"),
            ("--dot-blocked", "#F87171"),
            ("--glass-hi", "rgba(255,255,255,.12)"), ("--glass-lo", "rgba(255,255,255,.04)"),
            ("--part-hi", "rgba(255,255,255,.10)"), ("--part-lo", "rgba(255,255,255,.03)"),
            ("--hover-hi", "rgba(255,255,255,.14)"), ("--hover-lo", "rgba(255,255,255,.06)"),
            ("--sel-hi", "rgba(255,255,255,.16)"), ("--sel-lo", "rgba(255,255,255,.08)"),
            ("--now-hi", "rgba(255,255,255,.14)"), ("--now-lo", "rgba(255,255,255,.06)"),
            ("--pri-hi", "rgba(255,255,255,.96)"), ("--pri-lo", "rgba(225,228,234,.92)"),
            ("--on-pri", "#191F28"),
            ("--edge", "rgba(255,255,255,.14)"), ("--edge-top", "rgba(255,255,255,.3)"),
            ("--line", "rgba(255,255,255,.12)"),
            ("--shadow", "0 20px 50px rgba(0,0,0,.5)"),
            ("--part-shadow", "0 2px 10px rgba(0,0,0,.25)"),
            ("--sel-shadow", "0 12px 28px rgba(0,0,0,.45)"),
            ("--now-shadow", "0 28px 60px rgba(0,0,0,.55)"),
            ("--pri-shadow", "0 8px 22px rgba(0,0,0,.4)"),
            ("--kbd-line", "rgba(255,255,255,.2)"), ("--tint", "rgba(0,0,0,.60)"),
            ("--bar-tint", "rgba(0,0,0,.6)"),
        ):
            self.assertEqual(dark_tokens.get(name), value, "다크 토큰 %s" % name)

    def test_no_left_strip_and_no_transition_all(self):
        self.assertIsNone(re.search(r"border-left\s*:", self.css), "S11 은 왼쪽 띠를 금지한다")
        self.assertIsNone(re.search(r"transition\s*:\s*all\b", self.css), "A1 은 transition: all 을 금지한다")

    def test_theme_button_and_cookie(self):
        self.assertIn('class: "theme glass-bar"', self.text)
        self.assertIn('document.cookie = "html-theme=" + next + "; path=/; max-age=31536000; SameSite=Lax"', self.text)
        self.assertIn("localStorage.getItem('html-theme')", self.text)
        self.assertIn("localStorage.setItem(\"html-theme\", next)", self.text)
        self.assertIn('setAttribute("aria-label", isDark() ? t("themeToLight") : t("themeToDark"))', self.text)
        self.assertIn('event.code === "KeyT"', self.text)
        self.assertRegex(self.css, r"\.theme\s*\{[^}]*width:\s*40px;[^}]*height:\s*40px")
        self.assertIn(".theme { width: 44px; height: 44px; }", self.css)

    def test_submit_sits_in_the_top_bar_up_to_1023(self):
        self.assertRegex(self.css, r"\.topbar\s*\{[^}]*position:\s*sticky")
        self.assertIn(".actionbar { display: none; }", self.css)
        self.assertIn(".mbar-primary { display: inline-flex; height: 48px; }", self.css)
        self.assertIn('el("header", { class: "topbar glass-bar" }, [titleBlock, themeButton(), mbar])', self.text)
        self.assertIn('el("div", { class: "actionbar glass-bar" }', self.text)

    def test_contrast_on_the_panel_over_the_brightest_glow(self):
        root = dict(re.findall(r"(--[a-z0-9-]+):([^;]+);", re.search(r":root\{([^}]*)\}", self.css).group(1)))
        dark = dict(re.findall(r"(--[a-z0-9-]+):([^;]+);",
                               re.search(r':root\[data-theme="dark"\]\{([^}]*)\}', self.css).group(1)))

        def rgb(value):
            value = value.strip()
            if value.startswith("#"):
                value = value[1:]
                return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
            nums = [float(n) for n in re.findall(r"[0-9.]+", value)[:3]]
            alpha = float(re.findall(r"[0-9.]+", value)[3])
            return tuple(nums), alpha

        def channel(value):
            value = value / 255
            return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

        def luminance(color):
            return 0.2126 * channel(color[0]) + 0.7152 * channel(color[1]) + 0.0722 * channel(color[2])

        def ratio(fg, bg):
            a, b = luminance(fg), luminance(bg)
            if a < b:
                a, b = b, a
            return (a + 0.05) / (b + 0.05)

        # 패널이 놓이는 영역에서 가장 센 glow 가 --bg 와 절반씩 섞여 깔린 경우를 바탕으로 본다
        def backdrop(tokens):
            bg = rgb(tokens["--bg"])
            glow = rgb(tokens["--glow-1"])
            return tuple((bg[i] + glow[i]) / 2 for i in range(3))

        def panel(tokens):
            glass, alpha = rgb(tokens["--glass-hi"])
            tint, talpha = rgb(tokens["--tint"])
            base = tuple(tint[i] * talpha + backdrop(tokens)[i] * (1 - talpha) for i in range(3))
            return tuple(glass[i] * alpha + base[i] * (1 - alpha) for i in range(3))

        def primary_ratio(tokens):
            pri, palpha = rgb(tokens["--pri-lo"])
            base = backdrop(tokens)
            surface = tuple(pri[i] * palpha + base[i] * (1 - palpha) for i in range(3))
            return ratio(rgb(tokens["--on-pri"]), surface)

        def check(tokens, expected):
            surface = panel(tokens)
            for name, value, floor in (("--body", expected[0], 4.5), ("--muted", expected[1], 3.0),
                                       ("--accent-ink", expected[2], 4.5)):
                measured = ratio(rgb(tokens[name]), surface)
                self.assertGreaterEqual(measured, floor, "%s 대비 %.2f" % (name, measured))
                self.assertAlmostEqual(measured, value, places=2, msg="%s 대비" % name)

        check(root, (9.50, 6.15, 14.31))
        check(dark, (8.29, 5.54, 13.22))
        self.assertGreaterEqual(primary_ratio(root), 4.5)
        self.assertAlmostEqual(primary_ratio(root), 15.29, places=2)
        self.assertGreaterEqual(primary_ratio(dark), 4.5)
        self.assertAlmostEqual(primary_ratio(dark), 11.33, places=2)

    def test_backdrop_glow_is_one_blue_family(self):
        backdrop = re.search(r"\.backdrop\s*\{([^}]*)\}", self.css)
        self.assertIsNotNone(backdrop, ".backdrop rule not found")
        body = backdrop.group(1)
        self.assertNotIn("#", body, "배경 glow 는 색 리터럴이 아니라 토큰만 쓴다")
        self.assertNotIn("rgb(", body, "배경 glow 는 색 리터럴이 아니라 토큰만 쓴다")
        self.assertEqual(re.findall(r"var\((--glow-[0-9])\)", body),
                         ["--glow-1", "--glow-3", "--glow-1", "--glow-2"],
                         "배경은 블루 glow 네 자리만 쓴다")

        def hue(value):
            value = value.lstrip("#")
            r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
            high, low = max(r, g, b), min(r, g, b)
            delta = high - low
            if delta == 0:
                return 0
            if high == b:
                return 60 * (4 + (r - g) / delta)
            if high == g:
                return 60 * (2 + (b - r) / delta)
            return 60 * ((g - b) / delta) % 360

        for tokens, label in (
            (dict(re.findall(r"(--[a-z0-9-]+):([^;]+);", re.search(r":root\{([^}]*)\}", self.css).group(1))), "라이트"),
            (dict(re.findall(r"(--[a-z0-9-]+):([^;]+);",
                             re.search(r':root\[data-theme="dark"\]\{([^}]*)\}', self.css).group(1))), "다크"),
        ):
            for name in ("--glow-1", "--glow-2", "--glow-3"):
                measured = hue(tokens[name])
                self.assertTrue(210 <= measured <= 230,
                                "%s %s 색상이 블루 한 가족을 벗어났다: %.1f" % (label, name, measured))

    def test_no_blue_filled_button_and_no_old_blue_accent(self):
        for gone in ("#3182F6", "#1B64DA", "#5C9CF9", "#7DB1FF", "#2562B9",
                     "rgba(49,130,246", "rgba(92,156,249"):
            self.assertNotIn(gone, self.text, "1회차 블루 accent 가 남았다: %s" % gone)
        primary = re.search(r"\.btn\.primary\s*\{([^}]*)\}", self.css)
        self.assertIsNotNone(primary, ".btn.primary rule not found")
        body = primary.group(1).replace(" ", "")
        self.assertIn("linear-gradient(150deg,var(--pri-hi),var(--pri-lo))", body)
        self.assertNotIn("--accent-fill", body, "주 버튼은 블루가 아니라 그래파이트 유리다")
        self.assertIn("color:var(--on-pri)", body)

    def test_links_are_underlined(self):
        link = re.search(r"\n\s*a \{([^}]*)\}", self.css)
        self.assertIsNotNone(link, "a rule not found")
        self.assertIn("text-decoration: underline", link.group(1))
        self.assertNotIn("text-decoration: none", link.group(1))

    def test_keyboard_handler_reads_event_code_and_skips_composition(self):
        start = self.text.rindex('document.addEventListener("keydown", function (event) {')
        handler = self.text[start:]
        self.assertIn("event.isComposing", handler)
        self.assertLess(handler.index("event.isComposing"), handler.index('event.code === "KeyK"'))
        self.assertIn("event.metaKey || event.ctrlKey", handler)
        self.assertIn('event.code === "KeyT"', handler)
        self.assertIn('var LETTERS = "dslahruiwocmvxypqzb".split("");', self.text)
        self.assertIn("unitIndexOfPart(parts[letterIndex])", handler)
        self.assertIn("opacity: .35", self.css)

    def test_no_anywhere_on_body_headings_paragraphs_or_table_cells(self):
        banned = {"body", "h1", "h2", "h3", "h4", "p", "td", "th"}
        tag_re = re.compile(r"(?:^|[\s>+~])([a-zA-Z][a-zA-Z0-9-]*)(?=[.#\[:>\s+~)]|$)")
        for selector, body in self.rules():
            tags = {name.lower() for name in tag_re.findall(selector)}
            if tags & banned:
                self.assertNotIn("overflow-wrap: anywhere", body,
                                 "W1: %s 에 anywhere 가 남았다" % selector)
        body_rule = [body for selector, body in self.rules() if selector.strip() == "body"]
        self.assertTrue(body_rule, "body rule not found")
        self.assertIn("word-break: keep-all", body_rule[0])
        self.assertIn("overflow-wrap: break-word", body_rule[0])

    def test_selection_lifts_without_a_line_and_hover_never_draws_one(self):
        rules = {selector.strip(): body for selector, body in self.rules()}
        for selector, body in rules.items():
            if ":hover" in selector:
                self.assertNotIn("box-shadow", body, "S14: hover 가 선을 그린다: %s" % selector)
                self.assertNotIn("outline", body, "S14: hover 가 선을 그린다: %s" % selector)
                self.assertNotIn("border", body, "S14: hover 가 선을 그린다: %s" % selector)
        for selector, shadow in (
            (".card.now", "--now-shadow"),
            ('.opt:has(input[type="radio"]:checked)', "--sel-shadow"),
            (".pin-cell.active", "--sel-shadow"),
        ):
            self.assertIn(selector, rules, "%s rule not found" % selector)
            body = rules[selector]
            self.assertNotIn("outline", body, "S12: %s 에 outline" % selector)
            self.assertNotIn("1.5px", body, "S12: %s 에 1.5px 선" % selector)
            self.assertIn(shadow, body, "S12: %s shadow" % selector)
        self.assertIn("translateY(-2px)", rules['.opt:has(input[type="radio"]:checked)'])
        self.assertIn("translateY(-2px)", rules[".pin-cell.active"])
        check_rule = rules[".check"]
        self.assertIn("width: 22px", check_rule)
        self.assertIn("background: var(--accent-fill)", check_rule)
        self.assertIn('.opt:has(input[type="radio"]:checked) .check { display: grid; }', self.css)
        self.assertIn('class: "check"', self.text)


class DevToolsSession:
    """Chrome DevTools Protocol 을 websocket-client 없이 최소 프레임으로 주고받는다."""

    def __init__(self, url, timeout=20):
        parsed = urllib.parse.urlparse(url)
        self.sock = socket.create_connection((parsed.hostname, parsed.port), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        path = parsed.path + ("?" + parsed.query if parsed.query else "")
        request = (
            "GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\n"
            "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ) % (path, parsed.hostname, parsed.port, key)
        self.sock.sendall(request.encode("ascii"))
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("DevTools websocket handshake was closed")
            data += chunk
        head, self.buffer = data.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise RuntimeError("DevTools websocket handshake failed: %r" % head[:200])
        self.next_id = 0

    def _send_frame(self, opcode, payload):
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        header = bytearray([0x80 | opcode])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header += struct.pack("!H", length)
        else:
            header.append(0x80 | 127)
            header += struct.pack("!Q", length)
        self.sock.sendall(bytes(header) + mask + masked)

    def _recv(self, size):
        while len(self.buffer) < size:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("DevTools websocket was closed")
            self.buffer += chunk
        out, self.buffer = self.buffer[:size], self.buffer[size:]
        return out

    def _recv_message(self):
        message = b""
        while True:
            b1, b2 = self._recv(2)
            final, opcode = b1 & 0x80, b1 & 0x0F
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv(8))[0]
            payload = self._recv(length)
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0x8:
                raise RuntimeError("DevTools websocket was closed")
            message += payload
            if final:
                return message.decode("utf-8")

    def call(self, method, **params):
        self.next_id += 1
        message_id = self.next_id
        self._send_frame(0x1, json.dumps({"id": message_id, "method": method, "params": params}).encode("utf-8"))
        while True:
            message = json.loads(self._recv_message())
            if message.get("id") != message_id:
                continue
            if "error" in message:
                raise RuntimeError("DevTools %s failed: %s" % (method, message["error"]))
            return message.get("result", {})

    def evaluate(self, expression):
        result = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in result:
            raise RuntimeError("page script failed: %s" % json.dumps(result["exceptionDetails"], ensure_ascii=False)[:800])
        return result.get("result", {}).get("value")

    def close(self):
        try:
            self._send_frame(0x8, b"")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


def free_port():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


class BrowserScenarioTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.chrome = None
        self.session = None
        self.addCleanup(self.stop_browser)

    def stop_browser(self):
        if self.session:
            self.session.close()
            self.session = None
        if self.chrome and self.chrome.poll() is None:
            try:
                os.killpg(os.getpgid(self.chrome.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
        if self.chrome:
            try:
                self.chrome.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.chrome.kill()
                self.chrome.wait(timeout=5)
            self.chrome = None

    def js(self, expression):
        return self.session.evaluate(expression)

    def wait_for(self, expression, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.js(expression):
                    return
            except Exception:
                pass
            time.sleep(0.1)
        self.fail("페이지 상태가 %d초 안에 바뀌지 않았다: %s" % (timeout, expression))

    def open_html(self, page, width=1200, height=900, theme=None, touch=False, features=None):
        if not Path(CHROME).exists():
            self.fail("Chrome 이 없어 브라우저 시나리오를 실행할 수 없다: %s" % CHROME)
        port = free_port()
        args = [
            CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
            "--no-default-browser-check", "--disable-background-networking",
            "--user-data-dir=" + tempfile.mkdtemp(prefix="profile-", dir=str(self.tmp)),
            "--remote-debugging-port=%d" % port, "--window-size=%d,%d" % (width, height),
            page.resolve().as_uri(),
        ]
        self.chrome = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       start_new_session=True)
        deadline = time.time() + 30
        ws_url = None
        while time.time() < deadline and not ws_url:
            try:
                with urllib.request.urlopen("http://127.0.0.1:%d/json/list" % port, timeout=1) as response:
                    for target in json.loads(response.read().decode("utf-8")):
                        if target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                            ws_url = target["webSocketDebuggerUrl"]
                            break
            except Exception:
                pass
            if not ws_url:
                time.sleep(0.2)
        if not ws_url:
            self.fail("Chrome DevTools 엔드포인트가 30초 안에 뜨지 않았다")
        self.session = DevToolsSession(ws_url)
        self.session.call("Emulation.setDeviceMetricsOverride", width=width, height=height,
                          deviceScaleFactor=1, mobile=width < 1024)
        if touch:
            self.session.call("Emulation.setTouchEmulationEnabled", enabled=True, maxTouchPoints=5)
        # OS 모양과 상관없이 라이트에서 시작한다. 시스템 다크가 필요한 시험은 features 로 넘긴다
        media = list(features or [])
        if not any(item["name"] == "prefers-color-scheme" for item in media):
            media.append({"name": "prefers-color-scheme", "value": theme or "light"})
        self.session.call("Emulation.setEmulatedMedia", features=media)
        self.wait_for("document.readyState === 'complete' && !!document.getElementById('apq-summary')")

    def open_decider(self, requester_picks, width=1200, height=900, touch=False, theme=None, features=None):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["requester_picks"] = requester_picks
        source = self.tmp / "scenario.json"
        source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        page = self.tmp / "scenario.html"
        proc = run_render("render", str(source), "--out", str(page))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.open_html(page, width=width, height=height, touch=touch, theme=theme, features=features)

    def open_key_data(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        first = data["decisions"][0]["parts"][0]
        first["allow_custom"] = True
        first["options"] = [
            {"id": chr(ord("a") + index), "label": "선택지 %d" % (index + 1),
             "effect": "효과 %d" % (index + 1)}
            for index in range(12)
        ]
        data["decisions"][2]["parts"][0]["allow_custom"] = True
        source = self.tmp / "keys.json"
        source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        page = self.tmp / "keys.html"
        proc = run_render("render", str(source), "--out", str(page))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.open_html(page)

    def open_paste(self, width):
        page = self.tmp / "paste.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(page), "--paste")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.open_html(page, width=width, height=800)

    def open_submit(self, width):
        page = self.tmp / "submit.html"
        proc = run_render("render", str(EXAMPLE), "--out", str(page),
                          "--submit-url", "http://127.0.0.1:8123/tok/submit")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.open_html(page, width=width, height=800)

    def extreme_data(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        long_path = "/Users/demo/projects/shop/apps/support/src/knowledge/save-answer-info.ts"
        encoded_url = ("https://github.com/example/shop/blob/main/docs/"
                       "%EA%B2%B0%EC%A0%9C-%EC%9E%AC%EC%8B%9C%EB%8F%84-%EA%B8%B0%EC%A4%80.md"
                       "?focusedCommentId=210815")
        data["meta"]["title"] = ("결제 실패 뒤 재시도 화면과 알림 문구, 웹과 앱의 순서를 함께 정하는 "
                                 "아주아주 긴 결정 제목입니다 지금 확인 꼭 부탁드립니다")
        data["meta"]["intro"] = ["긴 경로 " + long_path + " 와 인코딩된 주소 " + encoded_url + " 를 확인합니다."]
        data["meta"]["sources"] = [{"label": encoded_url, "url": encoded_url}]
        base = json.loads(json.dumps(data["decisions"][0]))
        base["parts"][0]["allow_custom"] = True
        decisions = []
        for index in range(13):
            decision = json.loads(json.dumps(base))
            decision["id"] = "d%d" % (index + 1)
            decision["title"] = "결정 %d: %s" % (index + 1, decision["title"])
            for part_index, part in enumerate(decision["parts"]):
                part["id"] = decision["id"] if part_index == 0 else decision["id"] + "r"
            decision["background"] = [
                "색 값 여덟 개: #0E7C9A #3A0F5E #8A1F7A #242933 #4C6A88 #2E3440 #5E81AC #07000F"]
            decision["copy_blocks"] = [{"label": "긴 경로와 인코딩된 주소",
                                        "text": long_path + "\n" + encoded_url}]
            decisions.append(decision)
        data["decisions"] = decisions
        picks = {}
        for decision in decisions:
            for part in decision["parts"]:
                picks[part["id"]] = {"c": "a"}
        picks[decisions[0]["parts"][0]["id"]] = {"c": "x", "x": "직접 입력 " + encoded_url}
        data["requester_picks"] = picks
        data["requester_memos"] = {decisions[0]["id"]: "요청자 메모 " + long_path}
        return data

    def open_extreme(self, width, height, theme):
        source = self.tmp / "extreme.json"
        if not source.exists():
            source.write_text(json.dumps(self.extreme_data(), ensure_ascii=False), encoding="utf-8")
        page = self.tmp / "extreme.html"
        if not page.exists():
            proc = run_render("render", str(source), "--out", str(page))
            self.assertEqual(proc.returncode, 0, proc.stderr)
        self.open_html(page, width=width, height=height, theme=theme)

    def prepare_contrast_page(self, width, height, theme):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["requester_picks"] = {"d1": {"c": "a"}, "d2": {"c": "x", "x": "2026-10-14 출시"},
                                   "d3": {"c": "a"}, "d3r": {"c": "b"}}
        data["requester_memos"] = {"d1": "요청자 메모입니다"}
        source = self.tmp / "contrast.json"
        source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        page = self.tmp / "contrast.html"
        proc = run_render("render", str(source), "--out", str(page))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.open_html(page, width=width, height=height, theme=theme)
        self.js("""
          (function () {
            document.querySelectorAll("details").forEach(function (node) { node.open = true; });
            var probe = document.createElement("span");
            probe.id = "contrast-probe";
            probe.textContent = "경고 문구입니다";
            probe.style.cssText = "display:block;color:var(--req);font-size:15px;line-height:22.5px;margin-top:8px";
            document.querySelector(".htext").appendChild(probe);
            var hide = document.createElement("style");
            hide.textContent = ".topbar,.actionbar,.theme,.mobilebar,.ic,.key,.check,.badge,.cmark,.dot{visibility:hidden!important}";
            document.head.appendChild(hide);
            return true;
          })()
        """)
        self.js(PIXEL_CONTRAST_JS)

    def worst_contrast(self, selector, limit=2):
        count = self.js("document.querySelectorAll(%s).length" % json.dumps(selector))
        worst = 99.0
        for index in range(min(count, limit)):
            scrolled = self.js("""
              (function (sel, i) {
                var el = document.querySelectorAll(sel)[i];
                var rect = el.getBoundingClientRect();
                if (rect.width < 4) return false;
                window.scrollBy(0, rect.top + rect.height / 2 - window.innerHeight * 0.28);
                return true;
              })(%s, %d)
            """ % (json.dumps(selector), index))
            if not scrolled:
                continue
            time.sleep(0.05)
            color = self.js("getComputedStyle(document.querySelectorAll(%s)[%d]).color"
                            % (json.dumps(selector), index))
            rect = self.js("""
              (function (sel, i) {
                var rect = document.querySelectorAll(sel)[i].getBoundingClientRect();
                return {x: Math.max(0, rect.left), y: Math.max(0, rect.top),
                        w: Math.min(rect.width, 400, window.innerWidth),
                        h: Math.min(rect.height, 60, window.innerHeight)};
              })(%s, %d)
            """ % (json.dumps(selector), index))
            if rect["w"] < 4 or rect["h"] < 2:
                continue
            self.js("""
              (function (sel, i) {
                var el = document.querySelectorAll(sel)[i];
                el.style.color = "transparent";
                el.querySelectorAll("*").forEach(function (node) { node.style.color = "transparent"; });
              })(%s, %d)
            """ % (json.dumps(selector), index))
            time.sleep(0.03)
            shot = self.session.call("Page.captureScreenshot", format="png")["data"]
            rgb = [float(n) for n in re.findall(r"[0-9.]+", color)[:3]]
            value = self.js("window.__worstContrast(%s, %d, %d, %d, %d, %s)" % (
                json.dumps(shot), int(rect["x"]), int(rect["y"]),
                int(rect["w"]), int(rect["h"]), json.dumps(rgb)))
            self.js("""
              (function (sel, i) {
                var el = document.querySelectorAll(sel)[i];
                el.style.color = "";
                el.querySelectorAll("*").forEach(function (node) { node.style.color = ""; });
              })(%s, %d)
            """ % (json.dumps(selector), index))
            if value is not None:
                worst = min(worst, value)
        return worst

    def code_line(self):
        return self.js("document.getElementById('apq-summary').textContent.split('\\n').pop()")

    def enable_filter(self):
        self.js("""
          (function () {
            var input = document.getElementById("apq-filter-rail");
            input.checked = true;
            input.dispatchEvent(new Event("change", { bubbles: true }));
            return true;
          })()
        """)

    def pick(self, radio_id):
        self.js("""
          (function () {
            var radio = document.getElementById("%s");
            radio.checked = true;
            radio.dispatchEvent(new Event("change", { bubbles: true }));
            return true;
          })()
        """ % radio_id)

    def key(self, code, key):
        self.js("document.dispatchEvent(new KeyboardEvent('keydown', { code: '%s', key: '%s', bubbles: true }))" % (code, key))

    def hidden_parts(self):
        return self.js("""
          ["d1", "d2", "d3", "d3r"].map(function (id) {
            return document.getElementById("apq-part-" + id).hidden;
          })
        """)

    def test_decider_filter_keys_skip_hidden_parts(self):
        self.open_decider({"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}})
        self.enable_filter()
        self.assertEqual(self.hidden_parts(), [False, True, True, True])

        # 필터가 켜진 채 d1 만 고르고 K·2 를 누르면, 숨은 d3 로 커서가 가면 안 된다
        self.pick("apq-d1-a")
        self.key("KeyK", "k")
        self.key("Digit2", "2")
        line = self.code_line()
        self.assertNotIn("d2=", line)
        self.assertNotIn("d3=", line)
        self.assertNotIn("d3r=", line)
        self.assertTrue(line.endswith("|d1=b"), line)

    def test_decider_primary_turns_the_filter_off_and_shows_the_next_part(self):
        self.open_decider({"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}})
        self.enable_filter()
        self.pick("apq-d1-a")
        self.js("document.querySelector('.actionbar .ab-right .btn').click()")
        self.assertFalse(self.js("document.getElementById('apq-filter-rail').checked"))
        self.assertFalse(self.js("document.getElementById('apq-filter-mobile').checked"))
        self.assertEqual(self.hidden_parts(), [False, False, False, False])

    def test_copy_success_scrolls_but_the_next_memo_input_does_not(self):
        self.open_decider({"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}})
        self.js("""
          (function () {
            window.__scrolls = 0;
            window.scrollTo = function () { window.__scrolls += 1; };
            Object.defineProperty(navigator, "clipboard", {
              configurable: true,
              value: { writeText: function () { return Promise.resolve(); } },
            });
            ["apq-d1-a", "apq-d2-a", "apq-d3-a", "apq-d3r-a"].forEach(function (id) {
              var radio = document.getElementById(id);
              radio.checked = true;
              radio.dispatchEvent(new Event("change", { bubbles: true }));
            });
            document.querySelector(".actionbar .ab-right .btn").click();
            return true;
          })()
        """)
        self.wait_for("!!document.querySelector('.done-banner.ok')")
        self.assertGreaterEqual(self.js("window.__scrolls"), 1)

        # 복사 뒤 메모를 처음 입력하면 결과가 오래됐다는 띠로 바뀌지만 화면은 튀지 않아야 한다
        self.js("window.__scrolls = 0")
        self.js("""
          (function () {
            var memo = document.querySelector("#apq-dec-d1 .memo textarea");
            memo.value = "새 메모";
            memo.dispatchEvent(new Event("input", { bubbles: true }));
            return true;
          })()
        """)
        self.wait_for("!!document.querySelector('.done-banner.no')")
        self.assertEqual(self.js("window.__scrolls"), 0)

    def test_text_entry_controls_hide_the_browser_default_border(self):
        self.open_decider({"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}})
        styles = self.js("""
          (function () {
            return {
              textarea: getComputedStyle(document.querySelector(".memo textarea")).borderTopStyle,
              custom: getComputedStyle(document.querySelector(".custom-input")).borderTopStyle,
            };
          })()
        """)
        self.assertEqual(styles, {"textarea": "none", "custom": "none"})

    def test_paste_page_on_mobile_puts_the_primary_in_the_top_bar(self):
        self.open_paste(360)
        self.assertEqual(self.js("window.innerWidth"), 360)
        self.assertNotEqual(self.js(
            "getComputedStyle(document.querySelector('.mobilebar .mbar-primary')).display"), "none")
        self.assertGreater(self.js(
            "document.querySelector('.mobilebar .mbar-primary').offsetHeight"), 0)
        self.assertEqual(self.js(
            "getComputedStyle(document.querySelector('.actionbar .btn.primary')).display"), "none")
        self.assertLessEqual(self.js("document.documentElement.scrollWidth"),
                             self.js("window.innerWidth"),
                             "360px 폭에서 가로 스크롤이 생겼다")

    def test_paste_top_button_copies_and_the_copied_text_applies(self):
        self.open_paste(360)
        self.js("""
          (function () {
            window.__copied = null;
            Object.defineProperty(navigator, "clipboard", {
              configurable: true,
              value: { writeText: function (text) { window.__copied = text; return Promise.resolve(); } },
            });
            ["apq-d1-a", "apq-d2-a", "apq-d3-a", "apq-d3r-a"].forEach(function (id) {
              var radio = document.getElementById(id);
              radio.checked = true;
              radio.dispatchEvent(new Event("change", { bubbles: true }));
            });
            document.querySelector(".mobilebar .mbar-primary").click();
            return true;
          })()
        """)
        self.wait_for("!!document.querySelector('.done-banner.ok')")
        self.assertIn("결과를 받은 메시지 스레드에 붙여 넣어 주세요",
                      self.js("document.querySelector('.done-banner .ds').textContent"))
        copied = self.js("window.__copied")
        self.assertIn("선택 코드: apq|demo-signup-revamp|v1|requester|", copied)
        reply = self.tmp / "reply.txt"
        reply.write_text(copied, encoding="utf-8")
        decisions = self.tmp / "decisions.json"
        decisions.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
        proc = subprocess.run([sys.executable, str(RENDER), "apply", str(decisions), str(reply)],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("applied: requester picks=4", proc.stdout)

    def test_paste_page_on_desktop_has_no_top_primary(self):
        self.open_paste(1280)
        self.assertEqual(self.js("getComputedStyle(document.querySelector('.mobilebar')).display"), "none")
        self.assertEqual(self.js(
            "getComputedStyle(document.querySelector('.mobilebar .mbar-primary')).display"), "none")

    def test_decider_page_on_mobile_puts_the_primary_in_the_top_bar(self):
        self.open_decider({"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}},
                          width=360)
        self.assertEqual(self.js("window.innerWidth"), 360)
        self.assertGreater(self.js(
            "document.querySelector('.mobilebar .mbar-primary').offsetHeight"), 0)
        self.assertEqual(self.js(
            "getComputedStyle(document.querySelector('.actionbar .ab-right .btn.primary')).display"), "none")

    def test_submit_top_button_sends_once_and_shows_progress(self):
        self.open_submit(360)
        self.js("""
          (function () {
            window.__fetchCalls = 0;
            window.fetch = function () {
              window.__fetchCalls += 1;
              return new Promise(function () {});
            };
            ["apq-d1-a", "apq-d2-a", "apq-d3-a", "apq-d3r-a"].forEach(function (id) {
              var radio = document.getElementById(id);
              radio.checked = true;
              radio.dispatchEvent(new Event("change", { bubbles: true }));
            });
            document.querySelector(".mobilebar .mbar-primary").click();
            return true;
          })()
        """)
        self.wait_for(
            "document.querySelector('.mobilebar .mbar-primary').textContent === '보내는 중'")
        self.assertEqual(self.js(
            "document.querySelector('.actionbar .ab-right .btn.primary').firstChild.nodeValue"), "보내는 중")
        self.assertEqual(self.js("window.__fetchCalls"), 1)

    def test_top_primary_switches_at_the_desktop_breakpoint(self):
        self.open_paste(1023)
        self.assertEqual(self.js("window.innerWidth"), 1023)
        self.assertGreater(self.js(
            "document.querySelector('.mobilebar .mbar-primary').offsetHeight"), 0)
        self.stop_browser()
        self.open_paste(1024)
        self.assertEqual(self.js("window.innerWidth"), 1024)
        self.assertEqual(self.js(
            "getComputedStyle(document.querySelector('.mobilebar .mbar-primary')).display"), "none")

    def test_theme_button_and_t_key_pin_the_choice(self):
        self.open_paste(1200)
        self.assertEqual(self.js("document.documentElement.dataset.theme || ''"), "")
        self.assertEqual(self.js("document.querySelector('.topbar .theme').getAttribute('aria-label')"), "다크 모드로")
        self.js("document.querySelector('.topbar .theme').click()")
        self.wait_for("document.documentElement.dataset.theme === 'dark'")
        self.assertEqual(self.js("document.querySelector('.topbar .theme').getAttribute('aria-label')"), "라이트 모드로")
        self.assertEqual(self.js("localStorage.getItem('html-theme')"), "dark")
        self.key("KeyT", "t")
        self.wait_for("document.documentElement.dataset.theme === 'light'")
        self.assertEqual(self.js("document.querySelector('.topbar .theme').getAttribute('aria-label')"), "다크 모드로")
        self.assertEqual(self.js("localStorage.getItem('html-theme')"), "light")

    def test_no_horizontal_scroll_at_four_widths(self):
        measured = {}
        for width in (375, 768, 1023, 1440):
            self.stop_browser()
            self.open_paste(width)
            scroll_width = self.js("document.documentElement.scrollWidth")
            inner_width = self.js("window.innerWidth")
            measured[width] = (scroll_width, inner_width)
            self.assertLessEqual(scroll_width, inner_width, "%dpx 폭에서 가로 넘침 %r" % (width, measured))
        self.assertEqual(sorted(measured), [375, 768, 1023, 1440])

    def test_part_letters_move_within_a_multi_part_decision(self):
        self.open_decider({"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}})
        self.assertEqual(self.js("document.querySelector('#apq-part-d3 .part-label .key').textContent"), "d")
        self.assertEqual(self.js("document.querySelector('#apq-part-d3r .part-label .key').textContent"), "s")
        self.key("KeyK", "k")
        self.key("KeyK", "k")
        self.key("KeyS", "s")
        self.key("Digit1", "1")
        self.assertTrue(self.code_line().endswith("|d3r=a"), self.code_line())

    def test_e_chooses_the_custom_field_on_a_single_part_card(self):
        self.open_key_data()
        self.key("KeyK", "k")
        self.key("KeyE", "e")
        self.assertTrue(self.js("document.querySelector('#apq-part-d2 input[value=\"x\"]').checked"))
        self.assertTrue(self.code_line().endswith("|d2=x"), self.code_line())
        self.assertEqual(self.js("document.activeElement.className"), "custom-input")

    def test_digits_pick_options_and_n_jumps_to_the_note(self):
        self.open_key_data()
        self.key("KeyK", "k")
        self.key("Digit2", "2")
        self.assertTrue(self.code_line().endswith("|d2=b"), self.code_line())
        self.key("KeyN", "n")
        self.assertEqual(self.js("document.activeElement.id"), "apq-note")

    def test_zero_and_first_letter_pick_options_past_nine(self):
        self.open_key_data()
        caps = self.js(
            "Array.from(document.querySelectorAll('#apq-part-d1 .opt .key'))"
            ".slice(9, 11).map(function (node) { return node.textContent; })")
        self.assertEqual(caps, ["0", "d"])
        self.key("Digit0", "0")
        self.assertTrue(self.code_line().endswith("|d1=j"), self.code_line())
        self.key("KeyD", "d")
        self.assertTrue(self.code_line().endswith("|d1=k"), self.code_line())

    def test_letters_choose_the_sub_menu_while_e_stays_custom(self):
        self.open_key_data()
        self.key("KeyK", "k")
        self.key("KeyK", "k")
        self.key("KeyS", "s")
        self.key("Digit1", "1")
        self.assertTrue(self.code_line().endswith("|d3r=a"), self.code_line())
        self.key("KeyD", "d")
        self.key("KeyE", "e")
        self.assertTrue(self.js("document.querySelector('#apq-part-d3 input[value=\"x\"]').checked"))
        self.assertIn("|d3=x", self.code_line())

    def test_1023_hides_the_bottom_bar_and_keeps_the_top_bar_sticky(self):
        self.open_paste(1023)
        self.assertEqual(self.js("getComputedStyle(document.querySelector('.actionbar')).display"), "none")
        self.assertEqual(self.js("getComputedStyle(document.querySelector('.topbar')).position"), "sticky")
        self.assertGreater(self.js("document.querySelector('.mobilebar .mbar-primary').offsetHeight"), 0)
        self.assertTrue(self.js("!!document.querySelector('.mobilebar').closest('.topbar')"))

    def test_copy_top_label_follows_the_bottom_label(self):
        self.open_paste(360)
        self.js("""
          (function () {
            Object.defineProperty(navigator, "clipboard", {
              configurable: true,
              value: { writeText: function () { return Promise.resolve(); } },
            });
            ["apq-d1-a", "apq-d2-a", "apq-d3-a", "apq-d3r-a"].forEach(function (id) {
              var radio = document.getElementById(id);
              radio.checked = true;
              radio.dispatchEvent(new Event("change", { bubbles: true }));
            });
            document.querySelector(".mobilebar .mbar-primary").click();
            return true;
          })()
        """)
        self.wait_for("!!document.querySelector('.done-banner.ok')")
        self.assertEqual(self.js(
            "document.querySelector('.mobilebar .mbar-primary').textContent"), "다시 복사")
        self.assertEqual(self.js(
            "document.querySelector('.actionbar .ab-right .btn.primary').firstChild.nodeValue"), "다시 복사")


    def test_extreme_content_keeps_to_the_viewport(self):
        measured = {}
        for width in (375, 768, 1023, 1440):
            for theme in ("light", "dark"):
                self.stop_browser()
                self.open_extreme(width, height=1000 if width >= 1024 else 900, theme=theme)
                scroll_width = self.js("document.documentElement.scrollWidth")
                inner_width = self.js("window.innerWidth")
                measured[(width, theme)] = (scroll_width, inner_width)
                self.assertLessEqual(scroll_width, inner_width,
                                     "%dpx %s 폭에서 가로 넘침 %r" % (width, theme, measured))
                self.assertGreater(self.js("document.querySelector('h1.title').textContent.length"), 60)
                # 이 템플릿에는 표 렌더러가 없어 W3 의 첫 열 시험 대상이 없다
                self.assertEqual(self.js("document.querySelectorAll('table').length"), 0)
        self.assertEqual(sorted(measured), [(375, "dark"), (375, "light"), (768, "dark"),
                                            (768, "light"), (1023, "dark"), (1023, "light"),
                                            (1440, "dark"), (1440, "light")])

    def test_pixel_contrast_over_the_strongest_glow(self):
        for width in (375, 1440):
            for theme in ("light", "dark"):
                self.stop_browser()
                self.prepare_contrast_page(width, height=812 if width == 375 else 1000, theme=theme)
                body = self.worst_contrast(".cquestion, .oeffect, .bgpanel p, .rationale p, .reqmemo p", 3)
                muted = self.worst_contrast(".cnum, .src, .part-label, .anote, .foot-note", 3)
                ink = self.worst_contrast(".ctitle, .otitle", 2)
                warn = self.worst_contrast("#contrast-probe", 1)
                self.assertGreaterEqual(body, 4.5, "%dpx %s 본문 대비 %.2f" % (width, theme, body))
                self.assertGreaterEqual(muted, 3.0, "%dpx %s 보조 대비 %.2f" % (width, theme, muted))
                self.assertGreaterEqual(ink, 4.5, "%dpx %s 제목 대비 %.2f" % (width, theme, ink))
                self.assertGreaterEqual(warn, 4.5, "%dpx %s 경고 대비 %.2f" % (width, theme, warn))

    def test_sibling_pressables_keep_their_gaps(self):
        self.open_decider({"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}})
        measured = self.js("""
          (function () {
            function distances(selector, horizontal) {
              var nodes = document.querySelectorAll(selector);
              var gaps = [];
              for (var i = 1; i < nodes.length; i++) {
                var before = nodes[i - 1].getBoundingClientRect();
                var after = nodes[i].getBoundingClientRect();
                gaps.push(horizontal ? after.left - before.right : after.top - before.bottom);
              }
              return gaps;
            }
            return {
              optGap: parseFloat(getComputedStyle(document.querySelector(".opts")).rowGap),
              tocGap: parseFloat(getComputedStyle(document.querySelector(".toc")).rowGap),
              rbtnsGap: parseFloat(getComputedStyle(document.querySelector(".rbtns")).rowGap),
              actionGap: parseFloat(getComputedStyle(document.querySelector(".ab-right")).columnGap),
              optDistances: distances("#apq-part-d1 .opt", false),
              tocDistances: distances(".toc button", false),
              actionDistances: distances(".ab-right .btn", true)
            };
          })()
        """)
        self.assertEqual(measured["optGap"], 12, "P2 선택지는 12")
        self.assertEqual(measured["tocGap"], 8, "P1 레일 항목은 8")
        self.assertEqual(measured["rbtnsGap"], 8)
        self.assertEqual(measured["actionGap"], 8)
        for key in ("optDistances", "tocDistances", "actionDistances"):
            for gap in measured[key]:
                self.assertGreaterEqual(gap, 7.5, "P8: %s 간격 %.1f" % (key, gap))
        self.stop_browser()
        self.open_decider({"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}},
                          width=1023)
        mobile = self.js("""
          (function () {
            var nodes = document.querySelectorAll(".toc button");
            var gaps = [];
            for (var i = 1; i < nodes.length; i++) {
              gaps.push(nodes[i].getBoundingClientRect().left - nodes[i - 1].getBoundingClientRect().right);
            }
            return {gap: parseFloat(getComputedStyle(document.querySelector(".toc")).columnGap), distances: gaps};
          })()
        """)
        self.assertEqual(mobile["gap"], 8, "P1 가로 목록도 8")
        for gap in mobile["distances"]:
            self.assertGreaterEqual(gap, 7.5, "P8: 가로 목록 간격 %.1f" % gap)

    def test_picked_option_and_current_card_carry_no_line(self):
        self.open_decider({"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}})
        self.pick("apq-d1-a")
        time.sleep(0.25)
        styles = self.js("""
          (function () {
            var picked = document.querySelector('#apq-part-d1 .opt:has(input:checked)');
            var card = document.querySelector(".card.now");
            var check = picked.querySelector(".check");
            return {
              pickedShadow: getComputedStyle(picked).boxShadow,
              pickedTransform: getComputedStyle(picked).transform,
              pickedOutline: getComputedStyle(picked).outlineStyle,
              checkDisplay: getComputedStyle(check).display,
              checkColor: getComputedStyle(check).backgroundColor,
              cardShadow: getComputedStyle(card).boxShadow,
              cardOutline: getComputedStyle(card).outlineStyle,
              cardBackground: getComputedStyle(card).backgroundImage
            };
          })()
        """)
        self.assertNotIn("inset 0 0 0 1.5px", styles["pickedShadow"])
        self.assertNotIn("inset 0 0 0 1px rgb(25, 31, 40)", styles["pickedShadow"])
        self.assertEqual(styles["pickedTransform"], "matrix(1, 0, 0, 1, 0, -2)")
        self.assertEqual(styles["pickedOutline"], "none")
        self.assertEqual(styles["checkDisplay"], "grid")
        self.assertEqual(styles["checkColor"], "rgb(25, 31, 40)")
        self.assertNotIn("inset 0 0 0 1.5px", styles["cardShadow"])
        self.assertNotIn("inset 0 0 0 1px rgb(25, 31, 40)", styles["cardShadow"])
        self.assertEqual(styles["cardOutline"], "none")
        self.assertIn("rgba(255, 255, 255, 0.82)", styles["cardBackground"])

    def test_below_768_only_the_submit_row_stays_pinned(self):
        self.open_paste(375)
        self.js("window.scrollTo(0, 500)")
        time.sleep(0.2)
        self.assertLessEqual(self.js(
            "document.querySelector('.topbar h1.title').getBoundingClientRect().bottom"), 0.5)
        self.assertGreater(self.js("document.querySelector('.mobilebar .mbar-primary').offsetHeight"), 0)
        self.assertTrue(self.js("parseFloat(getComputedStyle(document.querySelector('.topbar')).top) < 0"))
        self.stop_browser()
        self.open_paste(768)
        self.js("window.scrollTo(0, 500)")
        time.sleep(0.2)
        self.assertEqual(self.js("parseFloat(getComputedStyle(document.querySelector('.topbar')).top)"), 0)
        self.assertGreater(self.js(
            "document.querySelector('.topbar h1.title').getBoundingClientRect().bottom"), 0)

    def test_mobile_platform_rules_at_three_touch_sizes(self):
        for width, height in ((320, 568), (375, 667), (667, 375)):
            with self.subTest(size="%dx%d" % (width, height)):
                self.stop_browser()
                self.open_decider(DIFF_PICKS, width=width, height=height, touch=True)
                self.assertTrue(self.js("matchMedia('(hover: none)').matches"),
                                "(hover: none) 을 흉내 내지 못했다")
                viewport = self.js("document.querySelector('meta[name=\"viewport\"]').content")
                self.assertIn("width=device-width", viewport, "B1")
                self.assertIn("initial-scale=1", viewport, "B1")
                self.pick("apq-d2-x")
                controls = self.js("""
                  (function () {
                    return [].slice.call(document.querySelectorAll('input[type="text"], textarea, select'))
                      .filter(function (node) {
                        var style = getComputedStyle(node);
                        return style.display !== "none" && style.visibility !== "hidden"
                          && node.getBoundingClientRect().width > 0;
                      })
                      .map(function (node) {
                        return { name: node.id || node.className,
                                 size: parseFloat(getComputedStyle(node).fontSize) };
                      });
                  })()
                """)
                self.assertTrue(controls, "입력 칸을 찾지 못했다")
                for row in controls:
                    self.assertGreaterEqual(row["size"], 16, "B5: %r" % row)
                tiny = self.js("""
                  (function () {
                    var small = [];
                    [].slice.call(document.body.querySelectorAll("*")).forEach(function (node) {
                      if (node.closest("svg")) return;
                      if (/^(SCRIPT|STYLE|TITLE|META|LINK)$/.test(node.tagName)) return;
                      var style = getComputedStyle(node);
                      if (style.display === "none" || style.visibility === "hidden") return;
                      var hasText = [].slice.call(node.childNodes).some(function (child) {
                        return child.nodeType === 3 && child.textContent.trim();
                      });
                      if (!hasText) return;
                      var size = parseFloat(style.fontSize);
                      if (size < 12) small.push((node.className || node.tagName) + " " + size + "px");
                    });
                    return small;
                  })()
                """)
                self.assertEqual(tiny, [], "B9: 12px 미만 글자 %r" % tiny)
                targets = self.js("""
                  (function () {
                    var rows = [];
                    document.querySelectorAll("button, summary, label.opt, label.filter, .po-sum .links a")
                      .forEach(function (node) {
                        var style = getComputedStyle(node);
                        var rect = node.getBoundingClientRect();
                        if (style.display === "none" || style.visibility === "hidden"
                            || !rect.width || !rect.height) return;
                        rows.push({ what: (node.className || node.tagName) + " / "
                                           + node.textContent.trim().slice(0, 12),
                                    w: rect.width, h: rect.height });
                      });
                    return rows;
                  })()
                """)
                self.assertTrue(targets, "누를 요소를 찾지 못했다")
                for row in targets:
                    self.assertGreaterEqual(row["w"], 44, "L4: %r" % row)
                    self.assertGreaterEqual(row["h"], 44, "L4: %r" % row)
                links = self.js("""
                  (function () {
                    var box = document.querySelector(".po-sum .links");
                    if (!box) return null;
                    var items = [].slice.call(box.querySelectorAll("a"));
                    return { gap: parseFloat(getComputedStyle(box).rowGap),
                             heights: items.map(function (item) {
                               return item.getBoundingClientRect().height;
                             }) };
                  })()
                """)
                self.assertIsNotNone(links, "다른 항목 링크를 찾지 못했다")
                self.assertGreaterEqual(links["gap"], 8, "P8: 링크 세로 간격")
                for size in links["heights"]:
                    self.assertGreaterEqual(size, 44, "L4: 링크 누름 높이")

    def test_pinned_bar_keeps_one_row_under_80px(self):
        self.open_decider(DIFF_PICKS, width=375, height=667, touch=True)
        self.js("window.scrollTo(0, 1400)")
        time.sleep(0.3)
        measured = self.js("""
          (function () {
            var bar = document.querySelector(".topbar").getBoundingClientRect();
            var mobile = document.querySelector(".mobilebar").getBoundingClientRect();
            var pbar = document.querySelector(".mobilebar .pbar").getBoundingClientRect();
            var count = document.querySelector(".mobilebar .count").getBoundingClientRect();
            var next = document.querySelector(".mobilebar .btn.ghost").getBoundingClientRect();
            var primary = document.querySelector(".mobilebar .mbar-primary").getBoundingClientRect();
            return {
              titleBottom: document.querySelector(".topbar h1.title").getBoundingClientRect().bottom,
              barBottom: bar.bottom,
              pbarTop: pbar.top, pbarHeight: pbar.height,
              mobileTop: mobile.top,
              rowAligned: Math.abs(count.top - next.top) < 30 && Math.abs(next.top - primary.top) < 30,
              filterInBar: getComputedStyle(document.querySelector(".mobilebar .filter")).display,
              flowDisplay: getComputedStyle(document.querySelector(".flow-filter")).display,
              flowBeforeCards: document.querySelector(".flow-filter").nextElementSibling.tagName === "MAIN",
              primaryRight: primary.right, innerWidth: window.innerWidth
            };
          })()
        """)
        self.assertLessEqual(measured["titleBottom"], 0.5, "L8: 제목 줄은 스크롤과 함께 올라간다")
        self.assertLessEqual(measured["barBottom"], 80, "L8: 고정 띠는 80px 이하")
        self.assertEqual(measured["pbarHeight"], 2, "L8: 진행 막대는 2px 선")
        self.assertLessEqual(abs(measured["pbarTop"] - measured["mobileTop"]), 1,
                             "L8: 진행 막대는 제출 줄 위쪽 가장자리")
        self.assertTrue(measured["rowAligned"], "L8: 개수·미선택으로·주 버튼은 한 줄")
        self.assertEqual(measured["filterInBar"], "none", "L8: 필터는 고정 띠에서 뺀다")
        self.assertEqual(measured["flowDisplay"], "block", "L8: 필터는 본문 흐름에 둔다")
        self.assertTrue(measured["flowBeforeCards"], "L8: 필터는 첫 카드 위에 둔다")
        self.assertLessEqual(measured["primaryRight"], measured["innerWidth"] - 15.5,
                             "L7: 주 버튼이 줄 끝까지 찬다")

    def test_anchor_jump_lands_below_the_pinned_bar(self):
        self.open_decider(DIFF_PICKS, width=375, height=667, touch=True)
        self.js("location.hash = '#apq-part-d3'")
        time.sleep(0.8)
        measured = self.js("""
          (function () {
            var target = document.querySelector("#apq-part-d3");
            return { targetTop: target.getBoundingClientRect().top,
                     barBottom: document.querySelector(".topbar").getBoundingClientRect().bottom,
                     margin: getComputedStyle(target).scrollMarginTop,
                     pin: getComputedStyle(document.documentElement).getPropertyValue("--pin-h") };
          })()
        """)
        self.assertGreaterEqual(measured["targetTop"], measured["barBottom"] - 0.5,
                                "B8: 이동 대상이 고정 띠 뒤에 가린다: %r" % measured)
        margin = float(measured["margin"].replace("px", ""))
        self.assertGreaterEqual(margin, measured["barBottom"] + 11.5,
                                "B8: scroll-margin-top 은 띠 높이 + 12")
        self.stop_browser()
        self.open_decider(DIFF_PICKS, width=768, height=1024, touch=True)
        self.js("location.hash = '#apq-dec-d2'")
        time.sleep(0.8)
        measured = self.js("""
          (function () {
            var target = document.querySelector("#apq-dec-d2");
            return { targetTop: target.getBoundingClientRect().top,
                     barBottom: document.querySelector(".topbar").getBoundingClientRect().bottom,
                     margin: getComputedStyle(target).scrollMarginTop };
          })()
        """)
        self.assertGreaterEqual(measured["targetTop"], measured["barBottom"] - 0.5,
                                "B8: 768px 에서도 카드가 띠 아래에 닿는다: %r" % measured)

    def test_mobile_inputs_use_16px_and_desktop_keeps_15(self):
        self.open_decider(DIFF_PICKS, width=375, height=667, touch=True)
        self.pick("apq-d2-x")
        self.assertEqual(self.js("getComputedStyle(document.getElementById('apq-note')).fontSize"), "16px")
        self.assertEqual(self.js("getComputedStyle(document.querySelector('.custom-input')).fontSize"), "16px")
        self.stop_browser()
        self.open_decider(DIFF_PICKS, width=1023, height=768)
        self.pick("apq-d2-x")
        self.assertEqual(self.js("getComputedStyle(document.getElementById('apq-note')).fontSize"), "16px")
        self.stop_browser()
        self.open_decider(DIFF_PICKS, width=1440, height=900)
        self.pick("apq-d2-x")
        self.assertEqual(self.js("getComputedStyle(document.getElementById('apq-note')).fontSize"), "15px")
        self.assertEqual(self.js("getComputedStyle(document.querySelector('.custom-input')).fontSize"), "15px")

    def test_toast_opens_below_the_top_bar(self):
        self.open_decider(DIFF_PICKS, width=375, height=667, touch=True)
        self.js("""
          (function () {
            ["apq-d1-a", "apq-d2-a", "apq-d3-a", "apq-d3r-a"].forEach(function (id) {
              var radio = document.getElementById(id);
              radio.checked = true;
              radio.dispatchEvent(new Event("change", { bubbles: true }));
            });
            Object.defineProperty(navigator, "clipboard", {
              configurable: true,
              value: { writeText: function () { return Promise.reject(new Error("denied")); } },
            });
            document.execCommand = function () { return false; };
            document.querySelector(".mobilebar .mbar-primary").click();
            return true;
          })()
        """)
        self.wait_for("document.querySelector('.toast').classList.contains('show')")
        measured = self.js("""
          (function () {
            var toast = document.querySelector(".toast").getBoundingClientRect();
            return { top: toast.top, bottom: toast.bottom, width: toast.width,
                     barBottom: document.querySelector(".topbar").getBoundingClientRect().bottom,
                     vh: window.innerHeight, vw: window.innerWidth };
          })()
        """)
        self.assertGreaterEqual(measured["top"], measured["barBottom"] - 0.5,
                                "X8: 토스트는 상단 줄 아래에 뜬다: %r" % measured)
        self.assertLessEqual(measured["bottom"], measured["vh"], "X8: 토스트는 화면 안에 있다")
        self.assertLessEqual(measured["width"], measured["vw"] - 31.5, "B10: 토스트 폭")

    def test_320_comparison_columns_stay_inside_the_card(self):
        self.open_decider(DIFF_PICKS, width=320, height=568, touch=True)
        measured = self.js("""
          (function () {
            var scrollWidth = document.documentElement.scrollWidth;
            var clientWidth = document.documentElement.clientWidth;
            var rows = [].slice.call(document.querySelectorAll(".cside")).map(function (side) {
              var card = side.closest(".card").getBoundingClientRect();
              return { sideRight: side.getBoundingClientRect().right,
                       cardRight: card.right };
            });
            return { scrollWidth: scrollWidth, clientWidth: clientWidth, rows: rows };
          })()
        """)
        self.assertLessEqual(measured["scrollWidth"], measured["clientWidth"], "B11: 가로 넘침")
        for row in measured["rows"]:
            self.assertLessEqual(row["sideRight"], row["cardRight"] - 19.5,
                                 "B11: 비교 열이 카드 밖으로 나간다: %r" % row)

    def test_key_list_fits_a_landscape_phone(self):
        self.open_decider(DIFF_PICKS, width=667, height=375, touch=True)
        self.js("document.dispatchEvent(new KeyboardEvent('keydown', "
                "{ code: 'Slash', key: '?', shiftKey: true, bubbles: true }))")
        self.wait_for("!!document.querySelector('.keysheet-in')")
        measured = self.js("""
          (function () {
            var sheet = document.querySelector(".keysheet-in");
            var rect = sheet.getBoundingClientRect();
            return { top: rect.top, bottom: rect.bottom, height: rect.height,
                     overflowY: getComputedStyle(sheet).overflowY,
                     scrollHeight: sheet.scrollHeight, clientHeight: sheet.clientHeight,
                     vh: window.innerHeight };
          })()
        """)
        self.assertGreaterEqual(measured["top"], 0, "B7: 창이 화면 위로 넘친다")
        self.assertLessEqual(measured["bottom"], measured["vh"], "B7: 창이 화면 아래로 넘친다")
        self.assertEqual(measured["overflowY"], "auto", "B7: 창 안에서 스크롤한다")
        self.assertGreaterEqual(measured["scrollHeight"], measured["clientHeight"])

    def test_reduced_transparency_with_system_dark_is_opaque(self):
        self.open_decider(
            DIFF_PICKS, width=375, height=667, touch=True,
            features=[{"name": "prefers-reduced-transparency", "value": "reduce"},
                      {"name": "prefers-color-scheme", "value": "dark"}])
        measured = self.js("""
          (function () {
            var root = getComputedStyle(document.documentElement);
            return {
              rt: matchMedia("(prefers-reduced-transparency: reduce)").matches,
              dark: matchMedia("(prefers-color-scheme: dark)").matches,
              theme: document.documentElement.dataset.theme || "",
              glassHi: root.getPropertyValue("--glass-hi").trim(),
              partHi: root.getPropertyValue("--part-hi").trim(),
              head: getComputedStyle(document.querySelector(".doc-head")).backgroundImage,
              opt: getComputedStyle(document.querySelector(".opt")).backgroundImage
            };
          })()
        """)
        self.assertTrue(measured["rt"], "reduced-transparency 를 흉내 내지 못했다")
        self.assertTrue(measured["dark"], "시스템 다크를 흉내 내지 못했다")
        self.assertEqual(measured["theme"], "", "테마를 고정하지 않은 시스템 다크여야 한다")
        self.assertEqual(measured["glassHi"], "#1C1F28", "S10: 시스템 다크 유리는 불투명")
        self.assertEqual(measured["partHi"], "#2A2B31", "S10: 시스템 다크 부품은 불투명")
        self.assertIn("rgb(28, 31, 40)", measured["head"], "S10: 패널이 불투명해진다")
        self.assertIn("rgb(42, 43, 49)", measured["opt"], "S10: 부품이 불투명해진다")

    def test_requester_key_hint_names_the_key_list(self):
        self.open_paste(1200)
        hint = self.js("document.querySelector('.ab-keys').textContent")
        self.assertIn("키 목록", hint, "K13: 요청자 단계에도 글자를 붙인다")
        self.assertIn("?", hint)

    def test_touch_targets_are_at_least_44(self):
        self.open_decider({"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}},
                          width=375, touch=True)
        self.assertTrue(self.js("matchMedia('(hover: none)').matches"),
                        "(hover: none) 을 흉내 내지 못했다")
        rows = self.js("""
          (function () {
            var rows = [];
            document.querySelectorAll("button, summary, label.opt, label.filter").forEach(function (node) {
              var rect = node.getBoundingClientRect();
              var style = getComputedStyle(node);
              if (style.display === "none" || style.visibility === "hidden" || !rect.width || !rect.height) return;
              rows.push({ what: (node.className || node.tagName) + " / " + node.textContent.trim().slice(0, 12),
                          w: rect.width, h: rect.height });
            });
            return rows;
          })()
        """)
        self.assertTrue(rows, "누를 수 있는 요소를 찾지 못했다")
        for row in rows:
            self.assertGreaterEqual(row["w"], 44, "L4: 너비가 44 미만이다: %r" % row)
            self.assertGreaterEqual(row["h"], 44, "L4: 높이가 44 미만이다: %r" % row)

    def test_current_rail_item_takes_the_picked_glass(self):
        self.open_decider({"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}})

        def current():
            return self.js("""
              (function () {
                var buttons = [].slice.call(document.querySelectorAll(".toc button"));
                var cards = [].slice.call(document.querySelectorAll(".card"));
                var now = document.querySelector(".toc button.now");
                return {
                  count: document.querySelectorAll(".toc button.now").length,
                  railIndex: buttons.map(function (b) { return b.classList.contains("now"); }).indexOf(true),
                  cardIndex: cards.map(function (c) { return c.classList.contains("now"); }).indexOf(true),
                  background: now && getComputedStyle(now).backgroundImage,
                  shadow: now && getComputedStyle(now).boxShadow,
                  outline: now && getComputedStyle(now).outlineStyle,
                  weight: now && getComputedStyle(now).fontWeight
                };
              })()
            """)

        first = current()
        self.assertEqual(first["count"], 1, "S12: 레일의 지금 항목은 하나여야 한다")
        self.assertEqual(first["railIndex"], first["cardIndex"])
        self.assertIn("rgba(255, 255, 255, 0.98)", first["background"], "S12: 고른 선택지 유리를 쓴다")
        self.assertIn("0px 2px 10px", first["shadow"], "S12: 부품 그림자를 쓴다")
        self.assertEqual(first["outline"], "none", "S12: 선을 그리지 않는다")
        self.assertEqual(first["weight"], "600")
        self.key("KeyK", "k")
        time.sleep(0.15)
        second = current()
        self.assertEqual(second["count"], 1)
        self.assertEqual(second["railIndex"], second["cardIndex"])
        self.assertEqual(second["railIndex"], 1, "K 로 다음 항목으로 옮겨야 한다")

    def test_status_dots_use_the_shared_dot_tokens(self):
        self.open_decider({"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}})

        def dot():
            return self.js("""
              (function () {
                var node = document.querySelector(".toc .dot");
                return { cls: node.className,
                         width: getComputedStyle(node).width,
                         height: getComputedStyle(node).height,
                         background: getComputedStyle(node).backgroundColor,
                         shadow: getComputedStyle(node).boxShadow };
              })()
            """)

        left = dot()
        self.assertEqual(left["cls"], "dot")
        self.assertEqual((left["width"], left["height"]), ("8px", "8px"), "C12: 상태 점은 8px")
        self.assertIn("rgb(78, 89, 104)", left["shadow"], "C12: 남은 항목은 --muted 링")
        self.pick("apq-d1-a")
        time.sleep(0.1)
        done = dot()
        self.assertEqual(done["cls"], "dot done")
        self.assertEqual(done["background"], "rgb(16, 185, 129)", "C12: 완료 점은 --dot-done")
        self.pick("apq-d1-b")
        time.sleep(0.1)
        stamp = dot()
        self.assertEqual(stamp["cls"], "dot stamp")
        self.assertEqual(stamp["background"], "rgb(245, 158, 11)", "C12: 다른 항목은 --dot-now 채운 점")
        self.assertEqual(stamp["shadow"], "none", "C12: 채운 점에는 링을 더하지 않는다")

    def test_hex_values_render_as_swatch_chips(self):
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        data["meta"]["intro"] = ["팔레트 첫 값은 #3C82F0 입니다"]
        data["decisions"][0]["title"] = "<img src=x onerror=\"document.title='pwned'\"> #0E7C9A"
        data["decisions"][0]["question"] = "배경 #8A1F7A 을 쓸까요"
        data["decisions"][0]["background"] = ["값 #242933 확인"]
        part = data["decisions"][0]["parts"][0]
        part["options"][0]["label"] = "색 #3A0F5E 으로"
        part["options"][0]["effect"] = "본문 #4C6A88 적용"
        part["rationale"] = "대비가 좋은 #07000F"
        data["requester_memos"] = {"d1": "요청자 메모 #5E81AC"}
        data["requester_note"] = "전체 메모 #2E3440"
        data["requester_picks"] = {"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}}
        source = self.tmp / "hex.json"
        source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        page = self.tmp / "hex.html"
        proc = run_render("render", str(source), "--out", str(page))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.open_html(page)

        chips = self.js("""
          (function () {
            return [].slice.call(document.querySelectorAll("code.hex")).map(function (chip) {
              return { text: chip.textContent.trim(),
                       swatch: getComputedStyle(chip.querySelector("i")).backgroundColor,
                       width: getComputedStyle(chip.querySelector("i")).width,
                       wrap: getComputedStyle(chip).whiteSpace,
                       children: chip.children.length };
            });
          })()
        """)
        texts = sorted(chip["text"] for chip in chips)
        self.assertEqual(texts, sorted([
            "#3C82F0", "#0E7C9A", "#8A1F7A", "#242933", "#3A0F5E",
            "#4C6A88", "#07000F", "#5E81AC", "#2E3440",
        ]), "D3: hex 값마다 칩이 하나씩 붙는다")
        for chip in chips:
            self.assertEqual(chip["children"], 1, "D3: 칩에는 견본 하나만 둔다")
            self.assertEqual(chip["width"], "12px", "D3: 견본은 12px")
            self.assertEqual(chip["wrap"], "nowrap", "D3: 칩은 줄바꿈하지 않는다")
        swatches = {chip["text"]: chip["swatch"] for chip in chips}
        self.assertEqual(swatches["#0E7C9A"], "rgb(14, 124, 154)")
        self.assertEqual(swatches["#07000F"], "rgb(7, 0, 15)")

        # 텍스트로 들어온 태그는 그대로 글자로 남고 요소가 되지 않는다
        self.assertEqual(self.js("document.querySelectorAll('img').length"), 0)
        self.assertNotEqual(self.js("document.title"), "pwned")
        self.assertTrue(self.js(
            "document.querySelector('.ctitle').textContent.indexOf('<img src=x') === 0"),
            "hex 가 아닌 글자는 그대로 남는다")


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.decisions = self.tmp / "decisions.json"
        self.decisions.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")

    def apply(self, text, name="reply.txt"):
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return subprocess.run([sys.executable, str(RENDER), "apply", str(self.decisions), str(path)],
                              capture_output=True, text=True)

    def read(self):
        return json.loads(self.decisions.read_text(encoding="utf-8"))

    def test_apply_requester_writes_picks_and_memos(self):
        proc = self.apply(REQUESTER_REPLY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("applied: requester picks=4", proc.stdout)
        data = self.read()
        self.assertEqual(data["requester_picks"],
                         {"d1": {"c": "b"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}})
        self.assertEqual(data["requester_memos"], {"d1": "첫 화면에서 이탈이 많습니다"})
        self.assertEqual(data["requester_note"], "전체 메모입니다")

    def test_apply_decodes_messenger_entities(self):
        proc = self.apply(ENTITY_REPLY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.read()
        self.assertEqual(data["requester_picks"]["d2"], {"c": "x", "x": "A & B"})

    def test_apply_reads_an_unindented_memo(self):
        proc = self.apply(UNINDENTED_MEMO_REPLY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.read()
        self.assertEqual(data["requester_memos"], {"d1": "첫 항목 메모"})
        self.assertEqual(data["requester_note"], "전체 메모입니다")

    def test_apply_keeps_ampersands_that_are_not_messenger_entities(self):
        proc = self.apply(AMPERSAND_URL_REPLY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.read()
        self.assertEqual(data["requester_picks"]["d2"], {"c": "x", "x": "https://x.example/p?a=1&region=eu"})
        self.assertEqual(data["requester_memos"], {"d1": "https://x.example/p?a=1&not=2&para=3"})

    def test_apply_ignores_lines_after_the_selection_code(self):
        proc = self.apply(TRAILING_TEXT_REPLY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.read()["requester_memos"], {"d3": "진짜 메모"})

    def test_apply_requester_drops_requester_draft(self):
        data = self.read()
        data["requester_draft"] = {"picks": {"d1": {"c": "a"}}, "memos": {"d2": "초안 메모"}, "note": "초안"}
        self.decisions.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        proc = self.apply(REQUESTER_REPLY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.read()
        self.assertNotIn("requester_draft", data)
        self.assertEqual(data["requester_picks"]["d1"], {"c": "b"})

    def test_apply_requester_custom_value(self):
        proc = self.apply(CUSTOM_REPLY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = self.read()
        self.assertEqual(data["requester_picks"]["d2"], {"c": "x", "x": "이메일 주소로 다시 받기"})
        self.assertEqual(data["requester_memos"], {})
        self.assertEqual(data["requester_note"], "")

    def test_apply_decider_writes_result_and_diff(self):
        self.assertEqual(self.apply(REQUESTER_REPLY).returncode, 0)
        proc = self.apply(DECIDER_REPLY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads((self.tmp / "decision-result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["picks"],
                         {"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}})
        self.assertEqual(result["memos"], {"d3": "완료 문구는 이대로 갑니다"})
        self.assertEqual(result["note"], "")
        self.assertEqual(result["diff_from_requester"], ["d1"])
        self.assertIn("1. 소셜 로그인을 첫 화면에 두는가: 이메일 가입만 둔다", proc.stdout)
        self.assertIn("요청자와 다른 선택: 1개", proc.stdout)
        self.assertFalse((self.tmp / "po-result.json").exists())

    def test_apply_decider_skips_parts_the_requester_left_unpicked(self):
        # 요청자가 비워 둔 part 는 견줄 짝이 없으므로 결정권자가 골라도 불일치로 세지 않는다
        self.assertEqual(self.apply(REQUESTER_REPLY.replace("d2=a;", "")).returncode, 0)
        proc = self.apply(DECIDER_REPLY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads((self.tmp / "decision-result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["picks"]["d2"], {"c": "a"})
        self.assertEqual(result["diff_from_requester"], ["d1"])
        self.assertIn("요청자와 다른 선택: 1개", proc.stdout)

    def test_apply_legacy_po_reply_is_accepted(self):
        self.assertEqual(self.apply(REQUESTER_REPLY).returncode, 0)
        proc = self.apply(PO_REPLY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads((self.tmp / "decision-result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["picks"],
                         {"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}})
        self.assertEqual(result["diff_from_requester"], ["d1"])

    def test_apply_decider_on_skipped_requester_has_no_diff(self):
        data = self.read()
        data["skip_requester"] = True
        self.decisions.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        proc = self.apply(DECIDER_REPLY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads((self.tmp / "decision-result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["picks"],
                         {"d1": {"c": "a"}, "d2": {"c": "a"}, "d3": {"c": "a"}, "d3r": {"c": "b"}})
        self.assertNotIn("diff_from_requester", result)
        self.assertNotIn("요청자와 다른 선택", proc.stdout)

    def test_english_copy_text_applies(self):
        data = json.loads(EN_EXAMPLE.read_text(encoding="utf-8"))
        self.decisions.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        proc = self.apply(EN_REPLY)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("applied: requester picks=4", proc.stdout)
        data = self.read()
        self.assertEqual(data["requester_picks"],
                         {"d1": {"c": "b"}, "d2": {"c": "x", "x": "Ask for the email again"},
                          "d3": {"c": "a"}, "d3r": {"c": "b"}})
        self.assertEqual(data["requester_memos"], {"d1": "keep it above the fold"})
        self.assertEqual(data["requester_note"], "Ship it this week")

    def test_apply_requester_reply_on_skipped_data_is_refused(self):
        data = self.read()
        data["skip_requester"] = True
        self.decisions.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        proc = self.apply(REQUESTER_REPLY)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("requester phase was skipped", proc.stderr)

    def test_version_mismatch(self):
        proc = self.apply(REQUESTER_REPLY.replace("|v1|", "|v2|"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("version mismatch", proc.stderr)

    def test_unknown_part_id(self):
        proc = self.apply(REQUESTER_REPLY.replace("d1=b", "d9=b"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unknown part id: d9", proc.stderr)

    def test_unknown_option(self):
        proc = self.apply(REQUESTER_REPLY.replace("d1=b", "d1=z"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("unknown option z for part d1", proc.stderr)

    def test_missing_code_line(self):
        proc = self.apply("아무 내용도 없습니다\n")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no selection code line", proc.stderr)


class RemoteRenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.decisions = self.tmp / "decisions.json"
        self.decisions.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
        self.out = self.tmp / "page-requester-remote.html"

    def render(self, *args):
        return run_render("render", str(self.decisions), "--out", str(self.out), *args)

    def pin_of(self, stdout):
        lines = [line for line in stdout.splitlines() if line.startswith("pin: ")]
        self.assertEqual(len(lines), 1, stdout)
        return lines[0][len("pin: "):]

    def test_remote_page_is_locked_and_submits_to_the_artifact_db(self):
        proc = self.render("--pin", "--remote")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertRegex(self.pin_of(proc.stdout), r"^[0-9]{4}$")
        payload, text = payload_of(self.out)
        self.assertIs(payload["locked"], True)
        self.assertIs(payload["remote"], True)
        self.assertNotIn("submit_url", payload)
        self.assertIn("요청자", payload["title"])
        self.assertNotIn("디자이너", payload["title"])
        self.assertIn('api.use("db")', text)
        self.assertIn('db.doc("pickme/requester").set({', text)
        self.assertIn("body: buildText(),", text)
        self.assertIn("version: meta.version,", text)
        self.assertIn("submitted_at: new Date().toISOString(),", text)
        self.assertIn("var remoteMode = payload.remote === true;", text)
        self.assertIn('var submitMode = phase === "requester" && (!!submitUrl || remoteMode);', text)
        self.assertIn("function remoteUnavailable()", text)
        self.assertIn('t("toastRemoteUnavailable")', text)

    def test_remote_page_hides_plaintext_like_a_decider_lock(self):
        self.assertEqual(self.render("--pin", "--remote").returncode, 0)
        _, text = payload_of(self.out)
        data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        for decision in data["decisions"]:
            self.assertNotIn(decision["title"], text)

    def test_remote_pin_is_reused_from_state_json(self):
        first = self.render("--pin", "--remote")
        self.assertEqual(first.returncode, 0, first.stderr)
        pin = self.pin_of(first.stdout)
        state = json.loads((self.tmp / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["requester_pin"], pin)
        second = self.render("--pin", "--remote")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(self.pin_of(second.stdout), pin)

    def test_remote_honours_an_explicit_pin_value(self):
        proc = self.render("--pin", "--remote", "--pin-value", "0421")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.pin_of(proc.stdout), "0421")
        state = json.loads((self.tmp / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["requester_pin"], "0421")

    def test_remote_without_pin_is_refused(self):
        proc = self.render("--remote")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--remote requires --pin", proc.stderr)

    def test_remote_with_submit_url_is_refused(self):
        proc = self.render("--pin", "--remote", "--submit-url", "http://127.0.0.1:1/x/submit")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--submit-url cannot be combined with --pin", proc.stderr)


class IngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.decisions = self.tmp / "decisions.json"
        self.decisions.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")

    def body_file(self, text, name="body.json"):
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return path

    def ingest(self, path):
        return subprocess.run(
            [sys.executable, str(RENDER), "ingest", str(self.decisions), "--body", str(path)],
            capture_output=True, text=True)

    def reply_path(self):
        return self.tmp / "requester-reply.txt"

    def test_wrapped_document_writes_the_body(self):
        path = self.body_file(json.dumps(
            {"body": REQUESTER_REPLY, "version": 1, "submitted_at": "2026-11-07T10:00:00Z"},
            ensure_ascii=False))
        proc = self.ingest(path)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ingested: %s" % self.reply_path().resolve(), proc.stdout)
        self.assertEqual(self.reply_path().read_text(encoding="utf-8"), REQUESTER_REPLY)

    def test_bare_body_is_written(self):
        proc = self.ingest(self.body_file(REQUESTER_REPLY, "reply.txt"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.reply_path().read_text(encoding="utf-8"), REQUESTER_REPLY)

    def test_wrapped_version_mismatch_is_refused(self):
        path = self.body_file(json.dumps({"body": REQUESTER_REPLY, "version": 2}))
        proc = self.ingest(path)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("version mismatch (page v1, reply v2)", proc.stderr)
        self.assertFalse(self.reply_path().exists())

    def test_bare_body_version_mismatch_is_refused(self):
        proc = self.ingest(self.body_file(REQUESTER_REPLY.replace("|v1|", "|v2|"), "reply.txt"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("version mismatch", proc.stderr)
        self.assertFalse(self.reply_path().exists())

    def test_an_existing_reply_is_refused(self):
        self.reply_path().write_text("earlier reply\n", encoding="utf-8")
        proc = self.ingest(self.body_file(REQUESTER_REPLY, "reply.txt"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("reply exists", proc.stderr)
        self.assertEqual(self.reply_path().read_text(encoding="utf-8"), "earlier reply\n")

    def test_a_non_text_body_is_refused(self):
        path = self.body_file(json.dumps({"body": {"picks": {}}, "version": 1}))
        proc = self.ingest(path)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid body", proc.stderr)

    def test_a_bare_body_without_a_code_line_is_refused(self):
        proc = self.ingest(self.body_file("아무 내용도 없습니다\n", "reply.txt"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("no selection code line", proc.stderr)


class I18nTests(unittest.TestCase):
    def dictionary(self):
        text = (HERE / "template.html").read_text(encoding="utf-8")
        match = I18N_RE.search(text)
        self.assertIsNotNone(match, "I18N 사전을 찾지 못했다")
        return json.loads(match.group(0)[len("var I18N = "):-1])

    def test_both_languages_carry_the_same_keys(self):
        table = self.dictionary()
        self.assertEqual(set(table["ko"]), set(table["en"]))

    def test_english_dictionary_has_no_korean(self):
        table = self.dictionary()
        for key, value in table["en"].items():
            self.assertFalse(any("가" <= char <= "힣" for char in value),
                             "en 문구에 한국어가 남아 있다: %s" % key)

    def test_result_band_strings_exist_in_both_languages(self):
        table = self.dictionary()
        for key in ("tabSent", "tabCopied", "doneSent", "doneSentSub", "doneSubmittedBar",
                    "doneCopied", "doneCopiedSub", "doneCopiedBar", "doneStale", "donePastedSub"):
            self.assertIn(key, table["ko"])
            self.assertIn(key, table["en"])


if __name__ == "__main__":
    unittest.main()

"""Exercise the shared desktop and web appearance settings in Chrome."""
import json

import test_web_timeline as timeline

page = timeline.page
LANGUAGE = "document.querySelector('dialog.settings option[value=ja]')?.parentElement"


def appearance(page):
    page.eval("void freehandWorkbench.open('appearance')")
    page.wait_for(f"Boolean({LANGUAGE})")


def choose(page, value, label):
    page.eval(f"(() => {{ const select = {LANGUAGE}; select.value = {json.dumps(value)}; "
              "select.dispatchEvent(new Event('change')); })()")
    page.wait_for(f"{LANGUAGE}?.getAttribute('aria-label') === {json.dumps(label)}")


def test_language_picker_persists_and_switches_in_place(page):
    appearance(page)
    choose(page, "ja", "言語")
    assert page.eval("document.documentElement.lang") == "ja"
    assert page.eval("freehandTranslate('View all conversations')") == "すべての会話を表示"
    assert page.eval("freehandTranslate('Mark as unread')") == "未読にする"
    assert page.eval("freehandTranslate('Needs review: 2')") == "要確認：2"
    assert page.eval("document.querySelector('#settings span').textContent") == "設定"
    assert page.eval("document.querySelector('#dialog .page-head').textContent.includes('外観')")
    assert page.eval("document.querySelector('#dialog .pane').textContent.includes('ダーク')")
    assert page.eval("input.placeholder") == "質問や依頼を入力してください"
    assert page.eval("document.querySelector('.term-input').getAttribute('aria-label')") == "ターミナル入力"
    assert page.eval("freehandStorage.flush()")
    page.call("Page.reload")
    page.wait_for("document.documentElement?.lang === 'ja' && Boolean(window.freehandWorkbench)")
    appearance(page)
    assert page.eval(f"{LANGUAGE}.value") == "ja"
    choose(page, "zh", "语言")
    assert page.eval("document.querySelector('#settings span').textContent") == "设置"
    choose(page, "en", "Language")
    assert page.eval("document.querySelector('#settings span').textContent") == "Settings"
    assert page.eval("document.querySelector('#dialog .pane').textContent.includes('Dark')")
    assert page.eval("document.querySelector('#hide-side').title.startsWith('Hide the sidebar')")
    assert page.eval("document.querySelector('.term-input').getAttribute('aria-label')") == "Terminal input"


def test_japanese_chrome_leaves_content_untouched(page):
    page.eval("show({type:'user',text:'Settings',n:0}); show({type:'assistant',text:'Language'}); "
              "setInput('Appearance'); $('side').append(sessionRow({id:'example',title:'Settings'}, '')); "
              "freehandLanguage('ja')")
    assert page.eval("document.querySelector('#side .row[title=Settings] .name').textContent") == "Settings"
    assert page.eval("document.querySelector('#log .you').textContent.includes('Settings')")
    assert page.eval("document.querySelector('#log .say').textContent.includes('Language')")
    assert page.eval("input.value") == "Appearance"
    assert page.eval("document.querySelector('#hide-side').title.startsWith('サイドバーを隠す')")
    prompt = ("Use this branch's configured remote? Git credentials and hooks are used. "
              "Pull is fast-forward only; push never force-pushes. Push goes to origin/main.")
    assert page.eval(f"freehandTranslate({json.dumps(prompt)})").endswith("プッシュ先は origin/main です。")
    page.eval("void openSettings('defaults')")
    page.wait_for("document.querySelector('#dialog .pane')?.textContent.includes('進捗')")
    page.eval("dialog.close(); view.models = ['alpha']; prefetchModels = async () => {}; pickModelAndEffort()")
    page.wait_for("document.querySelector('.pop.models input')?.placeholder === 'モデル、接続先、提供元を検索'")
    page.wait_for("document.querySelector('.model-list .star')?.title.startsWith('お気に入りに追加')")


def test_native_options_follow_explicit_and_system_themes(page):
    appearance(page)
    dark = ["rgb(24, 24, 28)", "rgb(237, 237, 239)"]
    light = ["rgb(255, 255, 255)", "rgb(24, 24, 27)"]
    for system, theme, expected in (("light", "dark", dark), ("dark", "light", light),
                                    ("dark", "system", dark), ("light", "system", light)):
        page.call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": system}]})
        page.eval(f"applyTheme({json.dumps(theme)})")
        colors = page.eval(f"Array.from({LANGUAGE}.options, option => {{ const s = getComputedStyle(option); "
                           "return [s.backgroundColor, s.color]; })")
        assert colors == [expected] * 3

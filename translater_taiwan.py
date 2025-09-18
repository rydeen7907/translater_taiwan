"""
言語限定の翻訳アプリケーション
対応言語: 日本語、英語、台湾華語 (設定変更可能)
機能:
- テキスト翻訳
- 音声再生
- 音声認識 (マイク入力)
- 翻訳履歴の保存と管理
- 翻訳結果と音声のHTMLファイル保存
- 音声のMP3ファイル保存
"""

import tkinter as tk
import threading # スレッド
import os # ファイル操作
import asyncio # asyncioはgoogletransの非同期処理に使用
import base64 # 音声データをBase64にエンコード
import json # 履歴保存に使用
import re # ファイル名のサニタイズに使用
import io # メモリ上のバイトストリーム操作、PDF生成時の画像データ処理に使用
import textwrap # PDF生成時のテキスト折り返しに使用
import html # HTMLエスケープに使用
from queue import Queue, Empty # ワーカースレッドとの通信に使用
from functools import partial # partialを使ってコマンドに関数を渡す
from datetime import datetime # PDF生成時の日付取得に使用
from tkinter import filedialog
from tkinter import ttk, scrolledtext, messagebox
from googletrans import Translator

# gTTSとplaysoundは別途インストールが必要です
# pip install gtts playsound
from gtts import gTTS
from playsound import playsound

# 音声認識ライブラリ (別途インストールが必要)
# pip install SpeechRecognition PyAudio
try:
    import speech_recognition as sr
    SPEECH_RECOGNITION_AVAILABLE = True
except ImportError:
    SPEECH_RECOGNITION_AVAILABLE = False

# オフライン翻訳ライブラリ (別途インストールが必要)
# pip install argostranslate
try:
    import argostranslate.package
    import argostranslate.translate
    ARGOS_TRANSLATE_AVAILABLE = True
except ImportError:
    ARGOS_TRANSLATE_AVAILABLE = False

# 対応言語を定義 (表示名: 言語コード)
SUPPORTED_LANGUAGES = {
    '日本語': 'ja',
    '英語': 'en',
    '台湾華語': 'zh-tw'
}
LANGUAGE_NAMES = list(SUPPORTED_LANGUAGES.keys())

# Argos Translate用の言語コードマッピング
ARGOS_LANG_MAP = {
    'ja': 'ja',
    'en': 'en',
    'zh-tw': 'zh'}

# 履歴保存用のファイル名
HISTORY_FILE = "translation_history.json"

# 翻訳中メッセージ
TRANSLATING_MESSAGES = {
    '日本語': '翻訳中...',
    '英語': 'Translating...',
    '台湾華語': '翻譯中...'
}

class TranslationApp(tk.Tk):
    def __init__(self):
        super().__init__()

        self.speech_rate_var = tk.StringVar(value='normal')  # 'normal' or 'slow'
        self.src_lang_var = tk.StringVar(value=LANGUAGE_NAMES[0])
        self.dest_lang_var = tk.StringVar(value=LANGUAGE_NAMES[2])
        self.offline_mode_var = tk.BooleanVar(value=False)

        # 翻訳履歴を保存するリスト
        self.history_data = [] 
        # 履歴の重複チェックを高速化するためのセット
        self.history_set = set()
        self._load_history()

        # 翻訳処理用のワーカースレッドとキュー
        self.translation_queue = Queue()
        self.start_worker_thread()

        self.title("デスクトップ翻訳アプリ")
        self.geometry("550x650") # ウィンドウの高さを調整

        # --- GUIコンポーネントの作成 ---
        self.create_widgets()

        # ウィンドウを閉じる際のイベントをフック
        self.protocol("WM_DELETE_WINDOW", self.on_closing)
        # Escキーで終了するバインドを追加
        self.bind('<Escape>', self.on_escape_key)

    def on_escape_key(self, event=None):
        """Escキーでアプリケーションを終了する"""
        self.on_closing()
        
    def on_closing(self):
        """アプリケーション終了時に履歴を保存してウィンドウを閉じる"""
        self._save_history()
        self.destroy()

    def _load_history(self):
        """ファイルから履歴を読み込む"""
        if os.path.exists(HISTORY_FILE):
            try:
                with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                    self.history_data = json.load(f)
                    self.history_set = { (item['from_text'], item['to_text']) for item in self.history_data }
            except (json.JSONDecodeError, IOError) as e:
                messagebox.showerror("履歴読み込みエラー", f"履歴ファイルの読み込みに失敗しました。\n{e}")
                self.history_data = [] # 読み込み失敗時は履歴を空にする

    def _save_history(self):
        """現在の履歴をファイルに保存する"""
        try:
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                json.dump(self.history_data, f, ensure_ascii=False, indent=4)
        except IOError as e:
            print(f"履歴ファイルの保存に失敗しました: {e}")

    def create_widgets(self):
        # メインフレーム
        main_frame = ttk.Frame(self, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # --- 言語選択エリア ---
        lang_frame = ttk.LabelFrame(main_frame, text="言語")
        lang_frame.pack(fill=tk.X, pady=5)
        lang_frame.columnconfigure(0, weight=1)
        lang_frame.columnconfigure(2, weight=1)

        src_lang_menu = ttk.OptionMenu(lang_frame, self.src_lang_var, LANGUAGE_NAMES[0], *LANGUAGE_NAMES)
        src_lang_menu.grid(row=0, column=0, sticky="ew", padx=5, pady=5)

        swap_button = ttk.Button(lang_frame, text="⇔", command=self.swap_languages, width=4)
        swap_button.grid(row=0, column=1, padx=5, pady=5)

        dest_lang_menu = ttk.OptionMenu(lang_frame, self.dest_lang_var, LANGUAGE_NAMES[2], *LANGUAGE_NAMES)
        dest_lang_menu.grid(row=0, column=2, sticky="ew", padx=5, pady=5)

        # --- オフラインモード設定 ---
        offline_frame = ttk.Frame(main_frame)
        offline_frame.pack(fill=tk.X, pady=5)
        self.offline_checkbox = ttk.Checkbutton(offline_frame, text="オフラインモード (Argos Translate)", variable=self.offline_mode_var, command=self._toggle_offline_mode_ui)
        self.offline_checkbox.pack(anchor=tk.W)

        # --- テキスト入力エリア ---
        input_frame = ttk.Frame(main_frame)
        input_frame.pack(fill=tk.BOTH, expand=True, pady=5)

        input_label = ttk.Label(input_frame, text="翻訳するテキストを入力:")
        input_label.pack(anchor=tk.W)

        # 音声認識ボタン
        if SPEECH_RECOGNITION_AVAILABLE:
            self.mic_button = ttk.Button(input_frame, text="🎤 音声認識", command=self.start_recognition_thread)
            self.mic_button.pack(anchor=tk.E, pady=(0, 5))

        self.input_text = scrolledtext.ScrolledText(input_frame, wrap=tk.WORD, height=3, font=("Meiryo", 10))
        self.input_text.pack(fill=tk.BOTH, expand=True)
        
        # デフォルトの背景色をインスタンス変数として保存
        self.default_bg_color = self.input_text.cget("background")

        # --- ボタンフレーム ---
        button_frame = ttk.Frame(main_frame)
        button_frame.pack(fill=tk.X, pady=10)
        button_frame.columnconfigure(0, weight=1)
        button_frame.columnconfigure(1, weight=1)

        # --- 翻訳ボタン ---
        self.translate_button = ttk.Button(button_frame, text="翻訳する", command=self.start_translation_thread)
        self.translate_button.grid(row=0, column=0, sticky="ew", padx=(0, 5))

        # --- クリアボタン ---
        self.clear_button = ttk.Button(button_frame, text="クリア", command=self.clear_all_text)
        self.clear_button.grid(row=0, column=1, sticky="ew", padx=(5, 0))

        # --- 音声速度設定エリア ---
        audio_frame = ttk.LabelFrame(main_frame, text="音声設定")
        audio_frame.pack(fill=tk.X, pady=5, padx=2)

        normal_speed_rb = ttk.Radiobutton(audio_frame, text="標準", variable=self.speech_rate_var, value='normal')
        normal_speed_rb.pack(side=tk.LEFT, padx=10, pady=5)
        slow_speed_rb = ttk.Radiobutton(audio_frame, text="ゆっくり", variable=self.speech_rate_var, value='slow')
        slow_speed_rb.pack(side=tk.LEFT, padx=10, pady=5)

        # --- 翻訳結果エリア ---
        result_container = ttk.Frame(main_frame)
        result_container.pack(fill=tk.BOTH, expand=True, pady=(5, 0))

        result_header_frame = ttk.Frame(result_container)
        result_header_frame.pack(fill=tk.X)

        result_label = ttk.Label(result_header_frame, text="翻訳結果:")
        result_label.pack(side=tk.LEFT, anchor=tk.W)

        # --- 保存ボタン ---
        # packメソッドで side=tk.RIGHT を指定した場合、後から追加したウィジェットほど左側に配置される
        self.save_all_button = ttk.Button(result_header_frame, text="💾 まとめて保存", command=self.start_save_all_thread, state=tk.DISABLED)
        self.save_all_button.pack(side=tk.RIGHT, anchor=tk.E, padx=5)

        self.save_audio_button = ttk.Button(result_header_frame, text="💾 MP3保存", command=self.start_save_audio_thread, state=tk.DISABLED)
        self.save_audio_button.pack(side=tk.RIGHT, anchor=tk.E, padx=(0, 5))

        self.speak_button = ttk.Button(result_header_frame, text="🔊 再生", command=self.start_speak_thread, state=tk.DISABLED)
        self.speak_button.pack(side=tk.RIGHT, anchor=tk.E, padx=(0,5))

        self.result_text = scrolledtext.ScrolledText(result_container, wrap=tk.WORD, height=3, font=("Meiryo", 10), state=tk.DISABLED)
        self.result_text.pack(fill=tk.BOTH, expand=True, pady=(5, 0))

        # --- 翻訳履歴エリア ---
        self._create_history_frame(main_frame)
        
        # 起動時に読み込んだ履歴をUIに反映
        self._update_history_view()

        # --- ステータスバー ---
        self.status_var = tk.StringVar(value="準備完了")
        status_bar = ttk.Label(self, textvariable=self.status_var, relief=tk.SUNKEN, anchor=tk.W)
        status_bar.pack(side=tk.BOTTOM, fill=tk.X)

        # 全ウィジェット作成後にUIの初期設定を呼び出す
        self._toggle_offline_mode_ui()

    def _create_history_frame(self, parent):
        """翻訳履歴のUIを作成する"""
        history_frame = ttk.LabelFrame(parent, text="翻訳履歴")
        history_frame.pack(fill=tk.BOTH, expand=True, pady=(10, 0))

        # 検索フレーム
        search_frame = ttk.Frame(history_frame)
        search_frame.pack(fill=tk.X, padx=5, pady=(5, 0))

        self.history_search_entry = ttk.Entry(search_frame)
        self.history_search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        self.history_search_entry.bind("<Return>", self._search_history)

        search_button = ttk.Button(search_frame, text="検索", command=self._search_history)
        search_button.pack(side=tk.LEFT, padx=(0, 5))

        # ボタン用フレーム
        history_button_frame = ttk.Frame(history_frame)
        history_button_frame.pack(fill=tk.X, padx=5, pady=5)

        self.delete_selected_button = ttk.Button(history_button_frame, text="選択項目を削除", command=self._delete_selected_history, state=tk.DISABLED)
        self.delete_selected_button.pack(side=tk.RIGHT, padx=(5, 0))

        clear_button = ttk.Button(history_button_frame, text="履歴をクリア", command=self._clear_history)
        clear_button.pack(side=tk.RIGHT)

        reset_search_button = ttk.Button(history_button_frame, text="検索リセット", command=self._reset_search)
        reset_search_button.pack(side=tk.RIGHT, padx=(0, 5))

        save_pdf_button = ttk.Button(history_button_frame, text="PDF保存", command=self.start_save_history_as_pdf_thread)
        save_pdf_button.pack(side=tk.LEFT, padx=(5, 0))

        # 履歴表示用のTreeview
        tree_frame = ttk.Frame(history_frame)
        tree_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=(0, 5))

        # Treeviewのフォントスタイルを設定
        style = ttk.Style()
        style.configure("Treeview", font=("Meiryo", 10), rowheight=25)
        style.configure("Treeview.Heading", font=("Meiryo", 10, "bold"))

        self.history_tree = ttk.Treeview(tree_frame, columns=("from", "to"), show="headings")
        self.history_tree.heading("from", text="翻訳元テキスト")
        self.history_tree.heading("to", text="翻訳先テキスト")
        self.history_tree.column("from", width=250, anchor=tk.W)
        self.history_tree.column("to", width=250, anchor=tk.W)

        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.history_tree.yview)
        self.history_tree.configure(yscrollcommand=vsb.set)

        self.history_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        self.history_tree.bind("<<TreeviewSelect>>", self._on_history_select)
        self.history_tree.bind("<Delete>", self._delete_selected_history) # Deleteキーでの削除

    def _check_offline_availability(self):
        """オフラインモードが利用可能かチェックし、UIを更新する"""
        if not ARGOS_TRANSLATE_AVAILABLE:
            self.offline_mode_var.set(False)
            self.offline_checkbox.config(state=tk.DISABLED)

    def _toggle_offline_mode_ui(self):
        """オフラインモードの状態に応じてUIの配色を変更する"""
        self._check_offline_availability() # 先にライブラリの存在をチェック

        # 色を定義
        OFFLINE_BG_COLOR = "#E8F0F2" # 薄い青

        if self.offline_mode_var.get():
            # オフラインモードの色
            self.input_text.config(background=OFFLINE_BG_COLOR)
            self.result_text.config(background=OFFLINE_BG_COLOR)
        else:
            # デフォルトの色に戻す
            self.input_text.config(background=self.default_bg_color)
            self.result_text.config(background=self.default_bg_color)

    def start_translation_thread(self):
        """
        翻訳処理を別スレッドで実行し、GUIのフリーズを防ぐ
        """
        self.translate_button.config(state=tk.DISABLED)
        self.speak_button.config(state=tk.DISABLED)

        dest_lang_name = self.dest_lang_var.get()
        translating_message = TRANSLATING_MESSAGES.get(dest_lang_name, "翻訳中...")
        self.status_var.set(translating_message)

        # 結果表示エリアにも翻訳中メッセージを表示
        self.result_text.config(state=tk.NORMAL)
        self.result_text.delete("1.0", tk.END)
        self.result_text.insert("1.0", translating_message)
        self.result_text.config(state=tk.DISABLED)
        
        # 翻訳タスクをキューに追加
        task = {
            "text": self.input_text.get("1.0", tk.END).strip(),
            "src_lang": self.src_lang_var.get(),
            "dest_lang": dest_lang_name,
            "offline": self.offline_mode_var.get(),
            "callback": self.update_ui # 翻訳完了後にUIを更新するコールバック
        }
        self.translation_queue.put(task)

    def start_worker_thread(self):
        """翻訳処理を行うワーカースレッドを開始する"""
        worker = threading.Thread(target=self.translation_worker, daemon=True)
        worker.start()

    def translation_worker(self):
        """キューから翻訳タスクを取り出して処理する"""
        while True:
            try:
                task = self.translation_queue.get()
                
                text = task["text"]
                offline = task["offline"]
                callback = task["callback"]

                if not text:
                    self.after(0, callback, "テキストが入力されていません。", "準備完了")
                    continue

                if offline:
                    self._perform_offline_translation_with_check(task)
                else:
                    self.perform_translation(task)
            except Exception as e:
                self.after(0, task["callback"], f"予期せぬエラーが発生しました: {e}", "エラー")
    def perform_translation(self, task):
        """
        実際の翻訳処理を行う関数
        """
        original_text = task["text"]
        src_lang_name = task["src_lang"]
        dest_lang_name = task["dest_lang"]
        callback = task["callback"]

        # --- オンライン翻訳 (googletrans) ---
        loop = None
        try:
            src_code = SUPPORTED_LANGUAGES[src_lang_name]
            dest_code = SUPPORTED_LANGUAGES[dest_lang_name]

            # スレッド内でasyncioのイベントループを管理する
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

            async def do_translate():
                translator_async = Translator()
                translation = await translator_async.translate(original_text, src=src_code, dest=dest_code)
                return translation.text

            translated_text = loop.run_until_complete(do_translate())
            self.after(0, callback, translated_text, "翻訳完了 (オンライン)")

        except Exception as e:
            self.after(0, callback, f"翻訳エラー: {e}", "エラー")
        finally:
            if loop:
                loop.close()

    def _perform_offline_translation_with_check(self, task):
        """オフラインモデルのチェックと翻訳をまとめて行う"""
        src_lang_name = task["src_lang"]
        dest_lang_name = task["dest_lang"]
        callback = task["callback"]
        src_code = ARGOS_LANG_MAP.get(SUPPORTED_LANGUAGES[src_lang_name])
        dest_code = ARGOS_LANG_MAP.get(SUPPORTED_LANGUAGES[dest_lang_name])

        # 1. 必要なモデルがインストールされているか確認
        if not self._check_and_install_argos_model(src_code, dest_code):
            return # インストールがキャンセルされたか失敗した場合

        # 2. 翻訳実行
        self.perform_offline_translation(task)

    def _check_and_install_argos_model(self, from_code, to_code):
        """Argos Translateのモデルを確認し、なければインストールを促す"""
        installed_langs = {pkg.from_code for pkg in argostranslate.package.get_installed_packages()} | \
                          {pkg.to_code for pkg in argostranslate.package.get_installed_packages()}

        required_codes = {from_code, to_code}
        missing_codes = required_codes - installed_langs

        if missing_codes:
            lang_names_to_install = [name for name, code in SUPPORTED_LANGUAGES.items() if ARGOS_LANG_MAP.get(code) in missing_codes]
            msg = f"オフライン翻訳には、以下の言語モデルが必要です:\n{', '.join(lang_names_to_install)}\n\nダウンロードしますか？（時間がかかる場合があります）"
            
            if self.after(0, partial(messagebox.askyesno, "モデルのダウンロード", msg)):
                self.after(0, self.status_var.set, "言語モデルをダウンロード中...")
                try:
                    argostranslate.package.update_package_index()
                    available_packages = argostranslate.package.get_available_packages()
                    for package in available_packages:
                        if package.from_code in missing_codes or package.to_code in missing_codes:
                            package.install()
                    self.after(0, self.status_var.set, "ダウンロード完了。")
                    return True
                except Exception as e:
                    self.after(0, messagebox.showerror, "ダウンロードエラー", f"モデルのダウンロードに失敗しました:\n{e}")
                    return False
            else:
                self.after(0, self.update_ui, "オフライン翻訳がキャンセルされました。", "準備完了")
                return False
        return True

    def perform_offline_translation(self, task):
        """実際のオフライン翻訳処理を行う関数"""
        original_text = task["text"]
        src_code = ARGOS_LANG_MAP[SUPPORTED_LANGUAGES[task["src_lang"]]]
        dest_code = ARGOS_LANG_MAP[SUPPORTED_LANGUAGES[task["dest_lang"]]]
        callback = task["callback"]
        try:
            translated_text = argostranslate.translate.translate(original_text, src_code, dest_code)
            self.after(0, callback, translated_text, "翻訳完了 (オフライン)")
        except Exception as e:
            # エラーメッセージを翻訳結果エリアに表示する
            self.after(0, callback, f"オフライン翻訳エラー: {e}", "エラー")

    def update_ui(self, result, status):
        """
        翻訳結果とステータスをGUIに反映する
        """
        self.result_text.config(state=tk.NORMAL)
        self.result_text.delete("1.0", tk.END)
        self.result_text.insert("1.0", result)
        self.result_text.config(state=tk.DISABLED)

        self.status_var.set(status)
        self.translate_button.config(state=tk.NORMAL)

        # エラーでなく、テキストがあれば再生ボタンを有効化
        if result and "エラー" not in result:
            self.speak_button.config(state=tk.NORMAL)
            self.save_all_button.config(state=tk.NORMAL)
            self.save_audio_button.config(state=tk.NORMAL)
            # 履歴に追加
            self._add_to_history(
                self.src_lang_var.get(),
                self.input_text.get("1.0", tk.END).strip(),
                self.dest_lang_var.get(),
                result
            )
        else:
            self.speak_button.config(state=tk.DISABLED)
            self.save_all_button.config(state=tk.DISABLED)
            self.save_audio_button.config(state=tk.DISABLED)

    def swap_languages(self):
        """翻訳元と翻訳先の言語を入れ替える"""
        src = self.src_lang_var.get()
        dest = self.dest_lang_var.get()
        self.src_lang_var.set(dest)
        self.dest_lang_var.set(src)

    def clear_all_text(self):
        """入力と出力のテキストエリアをクリアする"""
        self.input_text.delete("1.0", tk.END)
        self.result_text.config(state=tk.NORMAL)
        self.result_text.delete("1.0", tk.END)
        self.result_text.config(state=tk.DISABLED)

        # 関連ボタンを非アクティブ化
        self.speak_button.config(state=tk.DISABLED)
        self.save_all_button.config(state=tk.DISABLED)
        self.save_audio_button.config(state=tk.DISABLED)
        self.status_var.set("準備完了")

    def _add_to_history(self, from_lang, from_text, to_lang, to_text):
        """翻訳履歴に新しい項目を追加し、表示を更新する。"""
        history_item = {
            "from_lang": from_lang,
            "from_text": from_text,
            "to_lang": to_lang,
            "to_text": to_text
        }
        # テキストのタプルで重複をチェック
        history_tuple = (from_text, to_text)

        # 重複を避ける
        if history_tuple not in self.history_set:
            self.history_data.insert(0, history_item)
            self.history_set.add(history_tuple)
            # 履歴が多すぎたら古いものから削除 (例: 100件)
            if len(self.history_data) > 100:
                removed_item = self.history_data.pop()
                self.history_set.remove((removed_item['from_text'], removed_item['to_text']))
            self._update_history_view() # 全件表示を更新

    def _update_history_view(self, data_to_display=None):
        """Treeviewの表示を現在の履歴データで更新する。"""
        if data_to_display is None:
            data_to_display = self.history_data

        # 既存のアイテムをクリア
        for i in self.history_tree.get_children():
            self.history_tree.delete(i)
        # 履歴データを追加
        for item in data_to_display:
            # Treeviewのiidには、self.history_data全体での元のインデックスを保存する
            original_index = self.history_data.index(item)
            from_display = (item["from_text"][:40] + '...') if len(item["from_text"]) > 40 else item["from_text"]
            to_display = (item["to_text"][:40] + '...') if len(item["to_text"]) > 40 else item["to_text"]
            self.history_tree.insert("", "end", iid=original_index, values=(from_display.replace('\n', ' '), to_display.replace('\n', ' ')))

    def _clear_history(self):
        """翻訳履歴をクリアする。"""
        if messagebox.askyesno("確認", "すべての翻訳履歴を削除しますか？"):
            self.history_data.clear()
            self.history_set.clear()
            self.delete_selected_button.config(state=tk.DISABLED)
            self._update_history_view()
            self._save_history() # 変更をファイルに保存

    def _on_history_select(self, event):
        """履歴リストの項目が選択されたときの処理。"""
        selected_items = self.history_tree.selection()
        if not selected_items: # 選択が解除された場合
            self.delete_selected_button.config(state=tk.DISABLED)
            return

        item_id = int(selected_items[0])
        history_item = self.history_data[item_id]

        # テキストエリアに内容を復元
        self.input_text.delete("1.0", tk.END)
        self.input_text.insert("1.0", history_item["from_text"])
        
        # 翻訳結果とボタンの状態を更新
        self.update_ui(history_item["to_text"], "履歴から復元しました")

        # 言語を復元
        self.src_lang_var.set(history_item["from_lang"])
        self.dest_lang_var.set(history_item["to_lang"])
        self.delete_selected_button.config(state=tk.NORMAL)

    def _delete_selected_history(self, event=None):
        """選択された履歴項目を削除する"""
        selected_items = self.history_tree.selection()
        if not selected_items:
            return

        # 複数の項目が選択されている場合も考慮（ただし現在のUIでは単一選択）
        # 削除するとインデックスがずれるため、後ろから削除する
        for item_id_str in reversed(selected_items):
            item_id = int(item_id_str)
            if 0 <= item_id < len(self.history_data):
                removed_item = self.history_data.pop(item_id)
                # セットからも削除
                self.history_set.remove((removed_item['from_text'], removed_item['to_text']))

        self.delete_selected_button.config(state=tk.DISABLED)
        self._update_history_view()
        self._save_history() # 変更をファイルに保存
        self.status_var.set("選択した履歴を削除しました")

    def _search_history(self, event=None):
        """履歴をキーワードで検索する"""
        # 入力されたキーワードを小文字に変換
        keyword = self.history_search_entry.get().strip().lower()
        if not keyword:
            self._reset_search()
            return

        filtered_history = [
            item for item in self.history_data
            # 履歴のテキストも小文字に変換キーワードが含まれるかをチェック
            if keyword in item["from_text"].lower() or keyword in item["to_text"].lower()
        ]

        self._update_history_view(filtered_history)
        self.status_var.set(f"「{keyword}」の検索結果: {len(filtered_history)}件")

    def _reset_search(self):
        """検索をリセットして全履歴を表示する"""
        self.history_search_entry.delete(0, tk.END)
        self._update_history_view()
        self.status_var.set("準備完了")


    def start_recognition_thread(self):
        """音声認識を別スレッドで開始する"""
        if not SPEECH_RECOGNITION_AVAILABLE:
            messagebox.showwarning("機能なし", "音声認識ライブラリがインストールされていません。")
            return

        self.mic_button.config(state=tk.DISABLED)
        self.status_var.set("認識中... マイクに向かって話してください。")
        self.input_text.delete("1.0", tk.END)
        self.input_text.insert("1.0", "認識中...")

        thread = threading.Thread(target=self.perform_recognition)
        thread.start()

    def perform_recognition(self):
        """実際の音声認識処理を行う"""
        recognizer = sr.Recognizer()
        mic = sr.Microphone()
        lang_code = SUPPORTED_LANGUAGES[self.src_lang_var.get()]

        try:
            with mic as source:
                recognizer.adjust_for_ambient_noise(source) # ノイズ調整
                audio = recognizer.listen(source)

            # Google Web Speech API を使用して音声をテキストに変換
            recognized_text = recognizer.recognize_google(audio, language=lang_code)
            self.after(0, self.recognition_finished, recognized_text, None)

        except sr.UnknownValueError:
            self.after(0, self.recognition_finished, None, "音声を認識できませんでした。")
        except sr.RequestError as e:
            self.after(0, self.recognition_finished, None, f"音声認識サービスエラー: {e}")
        except Exception as e:
            self.after(0, self.recognition_finished, None, f"予期せぬエラーが発生しました: {e}")

    def recognition_finished(self, text, error):
        """音声認識完了後のUI更新"""
        self.input_text.delete("1.0", tk.END)
        if error:
            self.status_var.set(f"エラー: {error}")
        if text:
            self.input_text.insert("1.0", text)
            self.status_var.set("認識完了")
        self.mic_button.config(state=tk.NORMAL)

    def start_speak_thread(self):
        """音声再生を別スレッドで実行する"""
        text_to_speak = self.result_text.get("1.0", tk.END).strip()
        lang_code = SUPPORTED_LANGUAGES[self.dest_lang_var.get()]

        if not text_to_speak:
            return
        self.speak_button.config(state=tk.DISABLED)
        self.status_var.set(f"{lang_code} の音声を再生中...")

        thread = threading.Thread(target=self.perform_speak, args=(text_to_speak, lang_code))
        thread.start()

    def perform_speak(self, text, lang_code):
        """gTTSを使用して実際に音声を生成・再生する"""
        temp_filename = "temp_audio.mp3"
        try:
            # gTTSは再生速度を直接指定できず、slowフラグ(True/False)のみ
            # ラジオボタンの値に応じて低速再生フラグを設定
            is_slow = self.speech_rate_var.get() == 'slow'

            tts = gTTS(text=text, lang=lang_code, slow=is_slow)
            tts.save(temp_filename)
            playsound(temp_filename)
        except Exception as e:
            # エラーメッセージをメインスレッドで表示
            self.after(0, self.update_ui, f"音声再生エラー: {e}", "エラー")
        finally:
            if os.path.exists(temp_filename):
                os.remove(temp_filename)
            # UIの更新をメインスレッドに依頼
            self.after(0, self.speak_finished)

    def speak_finished(self):
        """音声再生が完了した後のUI更新"""
        self.speak_button.config(state=tk.NORMAL)
        self.status_var.set("準備完了")

    def start_save_all_thread(self):
        """テキストと音声をまとめて保存する処理を別スレッドで開始する"""
        filepath = filedialog.asksaveasfilename(
            defaultextension=".html",
            filetypes=[("HTMLファイル", "*.html"), ("すべてのファイル", "*.*")]
        )
        if not filepath:
            return

        self.save_all_button.config(state=tk.DISABLED)
        self.status_var.set("ファイル保存中...")

        thread = threading.Thread(target=self.perform_save_all, args=(filepath,))
        thread.start()

    def perform_save_all(self, filepath):
        """
        実際にテキストと音声をHTMLファイルにまとめて保存する
        """
        try:
            original_text = self.input_text.get("1.0", tk.END).strip()
            translated_text = self.result_text.get("1.0", tk.END).strip()
            src_lang_name = self.src_lang_var.get()
            dest_lang_name = self.dest_lang_var.get()
            dest_lang_code = SUPPORTED_LANGUAGES[dest_lang_name]

            # 1. 音声データをメモリ上で生成
            is_slow = self.speech_rate_var.get() == 'slow'
            tts = gTTS(text=translated_text, lang=dest_lang_code, slow=is_slow)
            
            mp3_fp = io.BytesIO()
            tts.write_to_fp(mp3_fp)
            mp3_fp.seek(0)

            # 2. 音声データをBase64にエンコード
            base64_audio_data = base64.b64encode(mp3_fp.read()).decode('utf-8')

            # 3. HTMLに埋め込むテキストをエスケープする
            escaped_original_text = html.escape(original_text)
            escaped_translated_text = html.escape(translated_text)

            # 3. HTMLコンテンツを作成
            html_content = f"""
<!DOCTYPE html>
<html lang="ja">
<head>
    <meta charset="UTF-8">
    <title>翻訳結果</title>
    <style>
        body {{
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, "Noto Sans", sans-serif, "Apple Color Emoji", "Segoe UI Emoji", "Segoe UI Symbol", "Noto Color Emoji";
            margin: 2em;
            line-height: 1.7;
            background-color: #fdfdfd;
            color: #333;
        }}
        .container {{ max-width: 800px; margin: 0 auto; padding: 20px; border: 1px solid #ddd; border-radius: 8px; box-shadow: 0 2px 5px rgba(0,0,0,0.05); background-color: #fff;}}
        h1, h2, h3 {{ color: #333; }}
        h1 {{ border-bottom: 2px solid #eee; padding-bottom: 10px; }}
        pre {{
            font-family: "Meiryo", "Hiragino Kaku Gothic ProN", "MS PGothic", sans-serif;
            font-size: 1rem;
            background-color: #f8f9fa;
            padding: 15px; border-radius: 5px; white-space: pre-wrap; word-wrap: break-word; border: 1px solid #eee;
        }}
        audio {{ width: 100%; margin-top: 15px; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>翻訳結果</h1>
        <h2>翻訳元 ({src_lang_name})</h2>
        <pre>{escaped_original_text}</pre>
        <h2>翻訳先 ({dest_lang_name})</h2>
        <pre>{escaped_translated_text}</pre>
        <h3>音声再生</h3>
        <audio controls src="data:audio/mpeg;base64,{base64_audio_data}">お使いのブラウザは音声再生に対応していません。</audio>
    </div>
</body>
</html>
            """

            # 4. HTMLファイルに書き込む
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(html_content.strip())

            self.after(0, messagebox.showinfo, "保存完了", f"ファイルを保存しました:\n{filepath}")

        except Exception as e:
            self.after(0, self.update_ui, f"HTML保存エラー: {e}", "エラー")
        finally:
            self.after(0, self.save_all_finished)

    def save_all_finished(self):
        """保存処理完了後のUI更新"""
        self.save_all_button.config(state=tk.NORMAL)
        self.status_var.set("準備完了")

    def _sanitize_filename(self, text):
        """テキストから安全なファイル名を生成する"""
        if not text:
            return "translation_audio"
        
        # ファイル名に使えない文字をアンダースコアに置換
        sanitized = re.sub(r'[\\/*?:"<>|]', "_", text)
        
        # 長すぎる場合は30文字に切り詰める
        return sanitized[:30]

    def start_save_audio_thread(self):
        """音声のみを保存する処理を別スレッドで開始する"""
        original_text = self.input_text.get("1.0", tk.END).strip()
        default_filename = self._sanitize_filename(original_text)

        filepath = filedialog.asksaveasfilename(
            initialfile=default_filename,
            defaultextension=".mp3",
            filetypes=[("MP3 Audio", "*.mp3"), ("すべてのファイル", "*.*")]
        )
        if not filepath:
            return

        self.save_audio_button.config(state=tk.DISABLED)
        self.status_var.set("音声ファイル保存中...")

        thread = threading.Thread(target=self.perform_save_audio, args=(filepath,))
        thread.start()

    def perform_save_audio(self, filepath):
        """
        実際に音声をMP3ファイルに保存する
        """
        try:
            translated_text = self.result_text.get("1.0", tk.END).strip()
            dest_lang_code = SUPPORTED_LANGUAGES[self.dest_lang_var.get()]

            # 音声データを生成
            is_slow = self.speech_rate_var.get() == 'slow'
            tts = gTTS(text=translated_text, lang=dest_lang_code, slow=is_slow)
            
            # ファイルに保存
            tts.save(filepath)

            self.after(0, messagebox.showinfo, "保存完了", f"音声ファイルを保存しました:\n{filepath}")

        except Exception as e:
            self.after(0, self.update_ui, f"MP3保存エラー: {e}", "エラー")
        finally:
            self.after(0, self.save_audio_finished)

    def save_audio_finished(self):
        """音声保存処理完了後のUI更新"""
        self.save_audio_button.config(state=tk.NORMAL)
        self.status_var.set("準備完了")

    def _open_pdf_settings_dialog(self):
        """PDF保存設定用のダイアログを開く"""
        dialog = tk.Toplevel(self)
        dialog.title("PDF保存設定")
        dialog.geometry("300x200")
        dialog.transient(self) # 親ウィンドウの上に表示
        dialog.grab_set() # モーダルにする

        # 設定値を保存する辞書
        settings = {
            "font_size": tk.IntVar(value=10),
            "margin_lr": tk.IntVar(value=50),
            "margin_tb": tk.IntVar(value=50),
            "cancelled": True
        }

        main_frame = ttk.Frame(dialog, padding="10")
        main_frame.pack(fill=tk.BOTH, expand=True)

        # --- 設定項目 ---
        ttk.Label(main_frame, text="フォントサイズ:").grid(row=0, column=0, sticky=tk.W, pady=5)
        ttk.Spinbox(main_frame, from_=6, to=20, textvariable=settings["font_size"]).grid(row=0, column=1, sticky="ew")

        ttk.Label(main_frame, text="左右の余白 (pt):").grid(row=1, column=0, sticky=tk.W, pady=5)
        ttk.Spinbox(main_frame, from_=20, to=100, textvariable=settings["margin_lr"]).grid(row=1, column=1, sticky="ew")

        ttk.Label(main_frame, text="上下の余白 (pt):").grid(row=2, column=0, sticky=tk.W, pady=5)
        ttk.Spinbox(main_frame, from_=20, to=100, textvariable=settings["margin_tb"]).grid(row=2, column=1, sticky="ew")

        # --- ボタン ---
        button_frame = ttk.Frame(main_frame)
        button_frame.grid(row=3, column=0, columnspan=2, pady=(20, 0))

        def on_ok():
            settings["cancelled"] = False
            dialog.destroy()

        def on_cancel():
            dialog.destroy()

        ok_button = ttk.Button(button_frame, text="OK", command=on_ok)
        ok_button.pack(side=tk.LEFT, padx=5)
        cancel_button = ttk.Button(button_frame, text="キャンセル", command=on_cancel)
        cancel_button.pack(side=tk.LEFT, padx=5)

        # EnterキーでOK、Escapeキーでキャンセル
        dialog.bind('<Return>', lambda e: on_ok())
        dialog.bind('<Escape>', lambda e: on_cancel())

        self.wait_window(dialog) # ダイアログが閉じるまで待つ

        if settings["cancelled"]:
            return None
        return {k: v.get() for k, v in settings.items() if k != "cancelled"}

    def start_save_history_as_pdf_thread(self):
        """履歴をPDFとして保存する処理を別スレッドで開始する"""
        if not self.history_data:
            messagebox.showinfo("情報", "保存する履歴がありません。")
            return

        filepath = filedialog.asksaveasfilename(
            initialfile="translation_history.pdf",
            defaultextension=".pdf",
            filetypes=[("PDFファイル", "*.pdf"), ("すべてのファイル", "*.*")]
        )
        if not filepath:
            return

        # 設定ダイアログを開く
        pdf_settings = self._open_pdf_settings_dialog()
        if not pdf_settings: # キャンセルされた場合
            return

        filepath = filedialog.asksaveasfilename(
            initialfile="translation_history.pdf",
            defaultextension=".pdf",
            filetypes=[("PDFファイル", "*.pdf"), ("すべてのファイル", "*.*")]
        )
        if not filepath:
            return

        self.status_var.set("PDFファイル保存中...")
        # ボタンを無効化
        for child in self.winfo_children():
            if isinstance(child, ttk.Frame):
                for widget in child.winfo_children():
                    if isinstance(widget, ttk.Button):
                        widget.config(state=tk.DISABLED)

        thread = threading.Thread(target=self.perform_save_history_as_pdf, args=(filepath, pdf_settings))
        thread.start()

    def perform_save_history_as_pdf(self, filepath, settings):
        """実際に履歴をPDFファイルに保存する (ヘッダー/フッター付き)"""
        try:
            from reportlab.pdfgen import canvas
            from reportlab.lib.pagesizes import A4
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.cidfonts import UnicodeCIDFont

            # 日本語フォントを登録
            pdfmetrics.registerFont(UnicodeCIDFont('HeiseiMin-W3'))

            c = canvas.Canvas(filepath, pagesize=A4)
            width, height = A4

            # --- ↓↓↓ ヘッダーとフッターを描画するヘルパー関数 ↓↓↓ ---
            def draw_header_footer(canvas, page_num, date_str):
                canvas.saveState()
                canvas.setFont('HeiseiMin-W3', 9)
                
                # ヘッダー
                canvas.drawString(margin_lr, height - margin_tb / 1.5, "翻訳履歴")
                canvas.drawRightString(width - margin_lr, height - margin_tb / 1.5, f"作成日時: {date_str}")
                
                # フッター (ページ番号)
                canvas.drawCentredString(width / 2, margin_tb / 2, f"- {page_num} -")
                
                canvas.restoreState()
            # --- ↑↑↑ ヘルパー関数ここまで ↑↑↑ ---

            # ユーザー設定を適用
            font_size = settings['font_size']
            margin_lr = settings['margin_lr']
            margin_tb = settings['margin_tb']

            # 設定に基づいて動的に値を計算
            line_height = font_size * 1.4
            # 描画可能領域の幅 (左右マージンを考慮)
            drawable_width = width - (margin_lr * 2)
            # 1行あたりの文字数 (おおよその計算)
            chars_per_line = int(drawable_width / (font_size * 0.6))

            # PDF生成情報
            generation_date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            page_number = 1

            # 最初のページのヘッダーとフッターを描画
            draw_header_footer(c, page_number, generation_date)

            # 本文の開始Y座標
            y_pos = height - margin_tb
            
            c.setFont('HeiseiMin-W3', font_size)

            for i, item in enumerate(self.history_data):
                # ページ下部に達したら改ページ
                # 描画しようとしているコンテンツのおおよその高さを考慮
                estimated_height = (len(textwrap.wrap(item['from_text'], width=chars_per_line)) + len(textwrap.wrap(item['to_text'], width=chars_per_line)) + 4) * line_height
                if y_pos - estimated_height < margin_tb:
                    c.showPage()
                    page_number += 1
                    draw_header_footer(c, page_number, generation_date)
                    c.setFont('HeiseiMin-W3', font_size)
                    y_pos = height - margin_tb

                c.drawString(margin_lr, y_pos, f"--- {i+1} ------------------------------------")
                y_pos -= line_height
                c.drawString(margin_lr + 10, y_pos, f"翻訳元 ({item['from_lang']}):")
                y_pos -= line_height
                
                # テキストを折り返して描画
                for line in textwrap.wrap(item['from_text'], width=chars_per_line):
                    c.drawString(margin_lr + 20, y_pos, line)
                    y_pos -= line_height

                y_pos -= 5
                c.drawString(margin_lr + 10, y_pos, f"翻訳先 ({item['to_lang']}):")
                y_pos -= line_height
                for line in textwrap.wrap(item['to_text'], width=chars_per_line):
                    c.drawString(margin_lr + 20, y_pos, line)
                    y_pos -= line_height
                y_pos -= line_height # 各項目の間のスペース

            c.save()
            self.after(0, messagebox.showinfo, "保存完了", f"PDFファイルを保存しました:\n{filepath}")

        except ImportError:
            self.after(0, self.update_ui, "PDF保存エラー: 'reportlab' が必要です。\n\npip install reportlab", "エラー")
        except Exception as e:
            self.after(0, self.update_ui, f"PDF保存エラー: {e}", "エラー")
        finally:
            self.after(0, self.save_history_as_pdf_finished)

    def save_history_as_pdf_finished(self):
        """PDF保存処理完了後のUI更新"""
        self.status_var.set("準備完了")
        # ボタンを再度有効化
        for child in self.winfo_children():
            if isinstance(child, ttk.Frame):
                for widget in child.winfo_children():
                    if isinstance(widget, ttk.Button):
                        widget.config(state=tk.NORMAL)
        # 状態に応じて一部ボタンを無効化
        if not self.result_text.get("1.0", tk.END).strip():
            self.speak_button.config(state=tk.DISABLED)
            self.save_all_button.config(state=tk.DISABLED)
            self.save_audio_button.config(state=tk.DISABLED)
        if not self.history_tree.selection():
            self.delete_selected_button.config(state=tk.DISABLED)


if __name__ == "__main__":
    app = TranslationApp()
    app.mainloop()
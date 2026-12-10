"""
拼音工具模組。

提供將中文文字轉換為音節序列與無調號連續拼音的函式，供詞庫音韻檢索使用。

主要函式：
  - ``to_syllables(text)``：回傳音節串列（Ticket 09 實作）。
  - ``to_pinyin(text)``：音節串列 join 成連續字串（向後相容）。

英文縮寫處理規則：
  1. **全大寫 token**（如 ``CPO``、``GCB``）：每個字母套用 ``_LETTER_PINYIN_MAP``，
     拆成多個音節（``CPO`` → ``['xi', 'pi', 'ou']``）。
  2. **4 個字母以上、非全大寫 token**（如 ``data``、``cloud``）：
     保留為單一小寫 token（``data`` → ``['data']``）。
  3. **3 個字母以下、非全大寫 token**（如 ``db``、``is``）：
     同樣保留為單一小寫 token。
  4. **中文字元**：每個字以 pypinyin 轉換為一個音節。
  5. **數字**：每個數字字元保留為獨立 token。
  6. **標點與空白**：略去。

英文字母→中文近似拼音對照表（``_LETTER_PINYIN_MAP``）：
  依字母在中文口語環境中最常見的中文近似發音設計，
  目標是讓 ASR 聽成中文字音後仍能與原縮寫拼音匹配。

  A→ei（誒）、B→bi（比）、C→xi（西）、D→di（滴）、E→yi（一）、
  F→aifu（艾夫）、G→ji（幾）、H→eichi（艾奇）、I→ai（艾）、
  J→jie（傑）、K→kai（凱）、L→aier（艾爾）、M→aimu（艾姆）、
  N→aien（艾恩）、O→ou（歐）、P→pi（批）、Q→qiu（丘）、
  R→ar（阿）、S→aisi（艾斯）、T→ti（踢）、U→you（由）、
  V→wei（維）、W→dabulyu（打不理由）、X→aikeisi（艾克斯）、
  Y→wai（歪）、Z→zi（賊）
"""

from __future__ import annotations

import re


# ── 英文字母→中文近似拼音對照表 ──────────────────────────────────────────
# 設計原則：依中文口語環境中最常見的字母讀音（無調號）設計，
# 使 ASR 聽成中文字後仍能與原縮寫拼音匹配。
_LETTER_PINYIN_MAP: dict[str, str] = {
    "A": "ei",       # A 聽起來像「誒」（ei）
    "B": "bi",       # B 聽起來像「比」（bi）
    "C": "xi",       # C 聽起來像「西」（xi）
    "D": "di",       # D 聽起來像「滴」（di）
    "E": "yi",       # E 聽起來像「一」（yi）
    "F": "aifu",     # F 聽起來像「艾夫」（aifu）
    "G": "ji",       # G 聽起來像「幾」（ji）
    "H": "eichi",    # H 聽起來像「艾奇」（eichi）
    "I": "ai",       # I 聽起來像「艾」（ai）
    "J": "jie",      # J 聽起來像「傑」（jie）
    "K": "kai",      # K 聽起來像「凱」（kai）
    "L": "aier",     # L 聽起來像「艾爾」（aier）
    "M": "aimu",     # M 聽起來像「艾姆」（aimu）
    "N": "aien",     # N 聽起來像「艾恩」（aien）
    "O": "ou",       # O 聽起來像「歐」（ou）
    "P": "pi",       # P 聽起來像「批」（pi）
    "Q": "qiu",      # Q 聽起來像「丘」（qiu）
    "R": "ar",       # R 聽起來像「阿」（ar）
    "S": "aisi",     # S 聽起來像「艾斯」（aisi）
    "T": "ti",       # T 聽起來像「踢」（ti）
    "U": "you",      # U 聽起來像「由」（you）
    "V": "wei",      # V 聽起來像「維」（wei）
    "W": "dabulyu",  # W 聽起來像「打不理由」（dabulyu）
    "X": "aikeisi",  # X 聽起來像「艾克斯」（aikeisi）
    "Y": "wai",      # Y 聽起來像「歪」（wai）
    "Z": "zi",       # Z 聽起來像「賊」（zi）
}


def to_syllables(text: str) -> list[str]:
    """將文字轉換為音節串列（無調號、小寫）。

    處理規則：
    - 中文字元：每個字以 pypinyin 轉換為一個音節。
    - 全大寫 ASCII token（縮寫）：每個字母套用 ``_LETTER_PINYIN_MAP``，
      拆成多個音節（``CPO`` → ``['xi', 'pi', 'ou']``）。
    - 其他 ASCII 字母 token（普通英文單字）：保留為單一小寫 token。
    - 數字：每個數字字元保留為獨立 token。
    - 標點與空白：略去。

    Args:
        text: 輸入字串（可混合中英文）

    Returns:
        音節串列，例如：
        - ``"資安署"`` → ``['zi', 'an', 'shu']``
        - ``"CPO"`` → ``['xi', 'pi', 'ou']``
        - ``"data"`` → ``['data']``
        - ``"資安 CPO"`` → ``['zi', 'an', 'xi', 'pi', 'ou']``
    """
    try:
        from pypinyin import lazy_pinyin, Style
    except ImportError as exc:
        raise ImportError("pypinyin 未安裝，請執行 pip install pypinyin") from exc

    syllables: list[str] = []

    # 以正則表達式分割：連續 ASCII 字母、連續數字、單個非 ASCII 字元
    for token in re.findall(r"[A-Za-z]+|[0-9]+|[^\x00-\x7F]", text):
        if re.match(r"^[A-Za-z]+$", token):
            # 判斷是否為全大寫縮寫
            if token.isupper():
                # 縮寫：每個字母套用對照表
                for letter in token:
                    syllables.append(_LETTER_PINYIN_MAP.get(letter, letter.lower()))
            else:
                # 普通英文單字（含混合大小寫）：保留為單一小寫 token
                syllables.append(token.lower())
        elif re.match(r"^[0-9]+$", token):
            # 數字：每個數字字元保留為獨立 token
            for digit in token:
                syllables.append(digit)
        else:
            # 非 ASCII 字元（中文字、全形符號等）：以 pypinyin 轉換
            py = lazy_pinyin(token, style=Style.NORMAL)
            if py and py[0] != token:
                # pypinyin 成功轉換（中文字）
                syllables.append(py[0])
            # 否則略去（全形標點、符號等）

    return syllables


def to_pinyin(text: str) -> str:
    """將文字轉換為無調號連續小寫拼音字串。

    此函式為 ``to_syllables`` 的便利包裝，將音節串列 join 後回傳，
    以保持向後相容（呼叫方取得 str，而非 list）。

    注意：自 Ticket 09 起，全大寫 ASCII token 會套用字母發音映射：
    例如 ``"GCB"`` 由舊行為的 ``"gcb"`` 改為 ``"jixibi"``。

    Args:
        text: 輸入字串（可混合中英文）

    Returns:
        無調號連續拼音，例如：
        - ``"資安署"`` → ``"zianshu"``
        - ``"CPO"`` → ``"xipiou"``
        - ``"data"`` → ``"data"``
    """
    return "".join(to_syllables(text))


def reindex_phonetic_pinyin(repo: "GlossaryRepo") -> int:
    """重新計算所有詞條的 phonetic_pinyin（套用最新字母映射表）。

    當 ``_LETTER_PINYIN_MAP`` 更新後（例如 Ticket 09 啟用字母發音），
    舊有以 ASCII 直通方式儲存的縮寫詞條（如 ``GCB`` → ``"gcb"``）
    需重新計算為新格式（``"gcb"`` → ``"jixibi"``）。

    此函式取出全部詞條，逐筆以 ``to_pinyin`` 重算後更新資料庫。

    Args:
        repo: GlossaryRepo 實作。

    Returns:
        更新筆數。
    """
    from pipeline.glossary.repo import GlossaryRepo  # noqa: F401（型別標注用）

    terms = repo.list_terms()
    updated = 0
    for term in terms:
        new_pinyin = to_pinyin(term.canonical_term)
        if new_pinyin != term.phonetic_pinyin:
            repo.update_phonetic_pinyin(term.id, new_pinyin)
            updated += 1
    return updated

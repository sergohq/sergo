"""textcheck.looks_broken: a text layer from a font without a character map, against real text in
several scripts."""

from processor_baseline.textcheck import looks_broken

# The text layer of page 1 of a PDF made from an hwp file. The page picture is a table in Korean.
BROKEN = "⨐ԟџⷤ ᎗ᑪሣ῏⣇Ⴗோ῏⦋ᶣए ٻᴸ䚽Ɒٻ ഗٻ㦹䚝ᴸ䚽Ɒ ᴸ䚽Ɒ⮹ ㍌ٻٻٻ⦑ٻٻ⇨ٻٻ㟝 ⵐᴸ㐐ὤ ⵐᴸ㨰ὤ ᴴᷝ 䚐ạ䋩᷸ 㠈⸨ 㢬Ạڇٻ"


def test_broken_text_layers_are_caught():
    assert looks_broken(BROKEN)


def test_real_text_in_other_scripts_is_not():
    assert not looks_broken("안구건조증의 약물요법 저자 홍길동 소속 한국대학교 약학과 學術諮問委員 개요 안구건조증")
    assert not looks_broken("こんにちは、これは日本語のテキストです。漢字とカタカナ、テストのための文章です。")
    assert not looks_broken("هذا نص عربي عادي يتحدث عن الطقس اليوم في المدينة الكبيرة والجميلة")
    assert not looks_broken("Это обычный русский текст о погоде в большом городе сегодня утром")
    assert not looks_broken("- 3 -")  # too short for a verdict


def test_chinese_is_not_broken_even_with_rare_characters():
    assert not looks_broken("国务院总理主持召开国务院常务会议，部署进一步做好稳就业工作，决定延续实施部分减税降费政策，推动经济持续回升向好。")
    assert not looks_broken("臺灣的教育部公布新課綱，國小一年級學生先學注音符號ㄅㄆㄇㄈ，再學習國字。家長表示，孩子學得很快。")
    # Many rare Han characters (CJK Extension A) are still Chinese text when most letters are Han:
    # old texts, Cantonese, personal names
    assert not looks_broken("㐀㐁㐂㐃㐄㐅㐆 古籍所載，其字多僻，學者考釋，各有異同。㑇㑳㒣㓁之屬，今罕用焉。")

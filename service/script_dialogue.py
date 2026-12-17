"""Parse spoken turns and on-screen captions in a shot without changing the source text."""
import re


def dialogue_parts(text):
    """Separate speaker turns and explicit trailing screen-caption annotations.

    Quoted labels remain spoken words; only a sentence boundary or a separate
    caption line starts an annotation. The original shot text is never changed.
    """
    text=text if isinstance(text,str) else ''
    turns=[];start=0;quote=None
    for i,char in enumerate(text):
        if quote:
            if char==quote:quote=None
        elif char in '“「『"':quote={'“':'”','「':'」','『':'』','"':'"'}[char]
        elif char=='\n' or (char in '；;' and re.match(r'\s*[^：:；;\n]{1,60}[：:]',text[i+1:])):
            turns.append(text[start:i].strip());start=i+1
    turns.append(text[start:].strip())
    spoken=[];captions=[]
    for turn in turns:
        quote=None
        for i,char in enumerate(turn):
            if quote:
                if char==quote:quote=None
            elif char in '“「『"':quote={'“':'”','「':'」','『':'』','"':'"'}[char]
            elif char=='字' and (not turn[:i].strip() or turn[:i].rstrip()[-1] in '。！？.!?；;”」』"'):
                marker=re.match(r'字幕\s*[：:]\s*(.+)',turn[i:],re.S)
                if marker:
                    captions.append(marker[1].strip());turn=turn[:i].rstrip();break
        if turn and turn!='无对白':spoken.append(turn)
    return spoken,captions


def dialogue_lines(text):
    return dialogue_parts(text)[0]


def on_screen_text(text):
    return dialogue_parts(text)[1]

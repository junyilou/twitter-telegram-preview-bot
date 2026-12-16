import re
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal

from telegram import (InlineKeyboardButton, InlineKeyboardMarkup,
                      InputMediaPhoto, Message)
from telegram import User as TelegramUser
from telegram.constants import MediaGroupLimit, MessageLimit, ParseMode
from telegram.error import BadRequest

from modules.fxtwitter import Tweet
from modules.fxtwitter import User as TwitterUser
from modules.util import disMarkdown, time_delta

url_regex = re.compile(r"\b(twitter|x)\.com/(.*?)/status/(\d+)", re.IGNORECASE)
BOUNDARY_MARKS = "\n。！？!?…；;"
SOFT_BOUNDARY_MARKS = " \t,，、:："

def utf16_length(text: str) -> int:
	return len(text.encode("utf-16-le")) // 2

def fit_tweet_text(text: str, render: Callable[[str], str], limit: int) -> str:
	if utf16_length(rendered := render(text)) <= limit:
		return rendered
	lower, upper = 0, len(text)
	while lower < upper:
		middle = (lower + upper + 1) // 2
		if utf16_length(render(text[:middle] + "…")) <= limit:
			lower = middle
		else:
			upper = middle - 1
	cut = lower
	for marks, window in ((BOUNDARY_MARKS, 80), (SOFT_BOUNDARY_MARKS, 24)):
		if (position := max(text.rfind(mark, 0, cut) for mark in marks)) >= max(0, cut - window):
			cut = position + 1
			break
	return render(text[:cut].rstrip() + "…")

def truncate_markdown(text: str, limit: int) -> str:
	if utf16_length(text) <= limit:
		return text
	lines = text.splitlines(keepends = True)
	for count in range(len(lines), 0, -1):
		candidate = "".join(lines[:count]).rstrip("\n") + "\n…"
		if utf16_length(candidate) <= limit:
			return candidate
	return "…"

def user_str(user: TwitterUser) -> str:
	return f"*{disMarkdown(user.name, extra = "*")}* [\\@{disMarkdown(user.screen_name)}]({user.url})"

def stat_str(tweet: Tweet) -> str:
	return "  ".join(f"{k} {v:,}" for k, v in {"👁️": tweet.view_count, "🔄": tweet.retweet_count,
		"♥️": tweet.favourites_count}.items() if v is not None)

def preview(tweet: Tweet) -> str:
	extra = ""
	diff = time_delta(dt1 = tweet.created, dt2 = datetime.now().astimezone(), items = 2)
	if tweet.quote_id:
		extra += f"\n*引用推文* [{tweet.quote_id}]({tweet.quote_url})"
	if tweet.reply_id:
		extra += f"\n*回复推文* [{tweet.reply_id}]({tweet.reply_url})"
	return f"*来自* {user_str(tweet.user)}\n*发表于* {diff} 前{extra}".strip()

def output(tweet: Tweet, from_user: Literal[True] | TelegramUser = True,
	forward_user: str | TelegramUser | None = None) -> str:
	shared = ""
	match from_user, forward_user:
		case TelegramUser(full_name = mu), str(du) | TelegramUser(full_name = du):
			shared = f"{disMarkdown(mu, wrap = "*", extra = "*")} 转发自 {disMarkdown(du, wrap = "*", extra = "*")}:"
		case TelegramUser(full_name = mu), _:
			shared = f"{disMarkdown(mu, wrap = "*", extra = "*")} 分享了:"
	video_strs, video_entities = [], [e for e in tweet.entities if e.telegram_type == "video"]
	if video_entities:
		if len(video_entities) == 1:
			video_strs = [f"🎬 [视频链接]({video_entities[0].url})", ""]
		else:
			video_strs = [" ".join([f"🎬 [视频{i + 1}]({v.url})" for i, v in enumerate(video_entities)]), ""]
	extra = []
	if tweet.quote_id:
		prefix, url = "", tweet.quote_url
		if tweet.quote:
			other = "另" if tweet.quote.user == tweet.user else ""
			prefix = f" {disMarkdown(tweet.quote.user.name, extra = "*")} 的{other}"
			url = tweet.quote.url
		extra.append(f"引用了{prefix}一条[推文]({url})")
	if tweet.reply_id:
		prefix, url = "", tweet.reply_url
		if tweet.reply:
			other = "另" if tweet.reply.user == tweet.user else ""
			prefix = f" {disMarkdown(tweet.reply.user.name, extra = "*")} 的{other}"
			url = tweet.reply.url
		extra.append(f"回复了{prefix}一条[推文]({url})")
	if extra:
		extra.append("")
	prefix = "\n".join([shared, "", *video_strs, user_str(tweet.user), *extra])
	def render(text: str) -> str:
		body = disMarkdown("\n\n".join([text, stat_str(tweet), tweet.url]), extra = "*")
		return f"{prefix}\n{body}"
	limit = MessageLimit.CAPTION_LENGTH if tweet.entities else MessageLimit.MAX_TEXT_LENGTH
	return fit_tweet_text(tweet.text, render, limit)

def generate_kwargs(tweet: Tweet, text: str) -> dict[str, Any]:
	def generate_keyboard() -> dict[str, InlineKeyboardMarkup]:
		try:
			assert tweet.reply_id or tweet.quote_id
			assert len(tweet.entities) <= 1
		except AssertionError:
			return {}
		buttons = [[]]
		if rid := tweet.reply_id:
			buttons[0].append(InlineKeyboardButton("补充回复内容", callback_data = f"TWEET _YES {rid}"))
		if qid := tweet.quote_id:
			buttons[0].append(InlineKeyboardButton("补充引用内容", callback_data = f"TWEET _YES {qid}"))
		if buttons[0]:
			button = InlineKeyboardButton("忽略补充内容", callback_data = "TWEET IGNORE _")
			if len(buttons[0]) > 1:
				buttons.append([button])
			else:
				buttons[0].append(button)
			return {"reply_markup": InlineKeyboardMarkup(buttons)}
		return {}

	kwargs: dict[str, Any] = {"parse_mode": ParseMode.MARKDOWN_V2, "do_quote": False}
	limit = MessageLimit.CAPTION_LENGTH if tweet.entities else MessageLimit.MAX_TEXT_LENGTH
	if utf16_length(text) > limit:
		text = truncate_markdown(text, limit)
	photos = [m for m in tweet.entities if m.type == "photo"]
	match len(tweet.entities):
		case 0:
			kwargs |= {"text": text, "disable_web_page_preview": True}
		case 1:
			e = tweet.entities[0]
			kwargs |= {"caption": text, e.telegram_type: e.url, "has_spoiler": tweet.sensitive}
		case _ if len(photos) == 1:
			kwargs |= {"caption": text, "photo": photos[0].image_url, "has_spoiler": tweet.sensitive}
		case _ if photos:
			kwargs |= {"caption": text, "media": [InputMediaPhoto(media = m.image_url,
				has_spoiler = tweet.sensitive) for m in photos]}
		case _:
			kwargs |= {"text": text, "disable_web_page_preview": True}
	kwargs.update(generate_keyboard())
	return kwargs

def redirect(t: Tweet) -> Tweet:
	while not t.entities:
		try:
			t = next(i for i in (t.retweet, t.reply, t.quote) if i)
		except StopIteration:
			break
	return t

async def match_send(message: Message, kwargs: dict[str, Any]) -> Message | None:
	sent = None
	try:
		match kwargs:
			case {"text": _}:
				sent = await message.reply_text(**kwargs)
			case {"photo": _}:
				sent = await message.reply_photo(**kwargs)
			case {"media": media, **rest}:
				chunks = [list(media[start:start + MediaGroupLimit.MAX_MEDIA_LENGTH])
					for start in range(0, len(media), MediaGroupLimit.MAX_MEDIA_LENGTH)]
				if len(chunks) > 1 and len(chunks[-1]) == 1:
					chunks[-1].insert(0, chunks[-2].pop())
				for index, chunk in enumerate(chunks):
					chunk_kwargs: dict[str, Any] = rest | {"media": chunk}
					if index:
						chunk_kwargs.pop("caption", None)
						chunk_kwargs.pop("parse_mode", None)
					sents = await message.reply_media_group(**chunk_kwargs)
					if sent is None:
						sent = sents[0]
			case {"video": _}:
				sent = await message.reply_video(**kwargs)
	except BadRequest:
		if "caption" in kwargs:
			kwargs = {"parse_mode": ParseMode.MARKDOWN_V2, "do_quote": False,
				"text": kwargs["caption"], "disable_web_page_preview": True}
			sent = await message.reply_text(**kwargs)
	return sent

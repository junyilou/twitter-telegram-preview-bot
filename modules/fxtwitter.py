import asyncio
import json
import re
from datetime import datetime
from html import unescape
from typing import Any, cast

from modules.util import request
lazy from modules.vxtwitter import get_tweet as get_vxtwitter_tweet

ACCEPT = ["jpg", "png", "gif", "mp4", "mov", "ts"]
DTFORMAT = "%a %b %d %H:%M:%S %z %Y"
MEDIA_TYPES = {"photo", "video", "gif"}

class User:
	def __init__(self, dct: dict[str, Any]) -> None:
		self.name: str = dct["name"]
		self.screen_name: str = dct["screen_name"]
		self.url: str = f"https://x.com/{self.screen_name}"
		self.avatar = re.sub(r"http[s]://pbs\.twimg\.com/profile_images/(\d+)/([^_/]+)(_[^./]+)?\.(\w+)",
				r"https://pbs.twimg.com/profile_images/\1/\2.\4", dct.get("avatar_url") or "")

	def __repr__(self) -> str:
		return f"<User: {self.name} (@{self.screen_name})>"

	def __eq__(self, other: object) -> bool:
		if not isinstance(other, User):
			return NotImplemented
		return self.screen_name == other.screen_name

class Entity:
	def __init__(self, dct: dict[str, Any], idx: int) -> None:
		self.idx: int = idx + 1
		self.twitter_type: str = dct["type"]
		self.type = {"gif": "animated_gif"}.get(self.twitter_type, self.twitter_type)
		if self.type == "photo":
			search1 = re.search(r"http[s]://pbs\.twimg\.com/media/([^\.]+)\.([a-z]+)", dct["url"])
			if search1:
				k, f = search1.groups()
				self.url = f"https://pbs.twimg.com/media/{k}?format={f}&name=orig"
				self.alter_url: str = self.url.replace("name=orig", "name=large")
				self.format: str = f
			elif re.search(r"http[s]://pbs\.twimg\.com/.*?\?(\w+=\w+)+", dct["url"]):
				self.url = re.sub(r"name=[^&]+", "name=orig", dct["url"])
				self.alter_url: str = dct["url"]
				assert (format := re.search(r"format=([a-z]+)", self.url)), "Cannot find format in URL"
				self.format = format.groups()[0]
			self.image_url: str = self.url
			self.telegram_type = "photo"
		elif self.type in ("video", "animated_gif"):
			self.url: str = dct["url"]
			self.alter_url: str = self.url
			self.image_url: str = dct.get("thumbnail_url") or ""
			self.format: str = "mp4"
			self.telegram_type = "video"
		else:
			raise ValueError(f"Unsupported Type: {self.twitter_type}")

	def __repr__(self) -> str:
		translate = {"photo": "Photo", "video": "Video", "animated_gif": "GIF"}
		return f"<{translate[self.type]} Entity {self.idx}>"

class Tweet:
	def __init__(self, dct: dict[str, Any], shout: bool = False) -> None:
		self.raw: dict[str, Any] = dct
		self.id: str = dct["id"]
		self.user: User = User(dct["author"])
		self.created: datetime = datetime.strptime(dct["created_at"], DTFORMAT)
		self.url: str = f"https://x.com/{self.user.screen_name}/status/{self.id}"

		self.text_short: str = unescape(dct["text"])
		self.text: str = self.text_short
		self.language: str | None = dct.get("lang")
		self.sensitive: bool = dct.get("possibly_sensitive", False)

		self.entities: list[Entity] = []
		for idx, item in enumerate((dct.get("media") or {}).get("all", [])):
			if not isinstance(item, dict) or item.get("type") not in MEDIA_TYPES:
				continue
			try:
				self.entities.append(Entity(item, idx))
			except Exception:
				if shout:
					raise
		self.entity_identifier: str = f"{self.user.screen_name}-{self.id}"

		self.quote: Tweet | None = None
		self.quote_id: str | None = None
		self.quote_url: str | None = None
		self.quote_user_screen_name: str | None = None
		if quote := dct.get("quote"):
			if quote.get("type") == "tombstone":
				self.quote_id = quote.get("id")
				if self.quote_id:
					self.quote_url = quote.get("url") or f"https://x.com/i/status/{self.quote_id}"
			else:
				self.quote = Tweet(quote)
				self.quote_id = self.quote.id
				self.quote_url = self.quote.url
				self.quote_user_screen_name = self.quote.user.screen_name

		self.reply: Tweet | None = None
		self.reply_id: str | None = None
		self.reply_url: str | None = None
		self.reply_user_screen_name: str | None = None
		if reply := dct.get("replying_to"):
			self.reply_id = reply.get("status")
			self.reply_user_screen_name = reply.get("screen_name")
			if self.reply_id:
				self.reply_url = reply.get("url") or f"https://x.com/{self.reply_user_screen_name}/status/{self.reply_id}"

		self.retweet: Tweet | None = None
		self.retweet_id: str | None = None

		self.favourites_count: int = dct["likes"]
		self.reply_count: int = dct["replies"]
		self.retweet_count: int = dct["reposts"]
		self.view_count: int | None = dct.get("views")

	def elements(self, accept: list[str] | None = None) -> list[str]:
		accept = accept or ACCEPT
		result, pattern = [], "|".join(accept)
		_ = [result.append(i[0]) for i in re.findall(r"[\'\"](http[^\"\']*\.(" + pattern +
			"))+[\'\"]?", json.dumps(self.raw, ensure_ascii = False)) if i[0] not in result]
		return sorted(result)

	def repr(self, display: bool = True) -> str:
		main = self.id
		user = f"by {self.user}" if display else ""
		media = f"{len(self.entities)} Media" if self.entities and display else ""
		quote = f"quote from: {self.quote.repr(display = False)}" if self.quote and display else ""
		retweet = f"retweet from: {self.retweet.repr(display = False)}" if self.retweet and display else ""
		reply = f"reply to: {self.reply.repr(display = False)}" if self.reply and display else ""
		text = ", ".join(i for i in [main, user, media, quote, retweet, reply] if i)
		return f"<Tweet {text}>"

	def __repr__(self) -> str:
		return self.repr(display = True)

def get_id(tweet_id: int | str) -> str:
	return re.findall(r"[0-9]{16,}", str(tweet_id))[0]

async def get_tweet(tweet_id: int | str, retry: int = 3, shout: bool = False, recursive: int = 0) -> Tweet | None:
	_retry = retry
	try:
		i = int(tweet_id)
	except ValueError:
		i = int(get_id(tweet_id))
	url = f"https://api.fxtwitter.com/2/status/{i}"
	tweet: Tweet | None = None
	for attempt in range(retry):
		try:
			output = await request(url, mode = "json", allow_redirects = False, ssl = False)
			if (code := output.get("code")) != 200:
				if code == 404:
					vxtweet = await get_vxtwitter_tweet(tweet_id, retry = retry, shout = shout, recursive = recursive)
					return cast(Tweet, vxtweet) if vxtweet is not None else None
				if 400 <= code < 500 and code != 429:
					if shout:
						raise ValueError(output.get("message") or f"fxtwitter error {code}")
					return None
				raise ValueError(output.get("message") or f"fxtwitter error {code}")
			assert (status := output.get("status"))
			tweet = Tweet(status, shout = shout)
			break
		except Exception:
			if shout:
				raise
			if attempt + 1 < retry:
				await asyncio.sleep(1)
	if isinstance(tweet, Tweet):
		if tweet.quote_id and recursive:
			tweet.quote = await get_tweet(tweet.quote_id, retry = _retry, recursive = recursive - 1)
		if tweet.reply_id and recursive:
			tweet.reply = await get_tweet(tweet.reply_id, retry = _retry, recursive = recursive - 1)
	return tweet

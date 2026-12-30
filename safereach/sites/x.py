"""X: search, profile, posts of a user, and a thread. Uses the GraphQL interface of the web client."""

import json
import re
from urllib.parse import urlencode, urlsplit

from ..errors import BAD_INPUT, NEED_LOGIN, NOT_FOUND, SITE_CHANGED, ReachError
from . import dig, json_reply

HOME = "/home"

# The public token of the X web client. It is the same for every visitor and is not a secret.
_BEARER = ("AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs"
           "%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA")

# Used only when the current id is not in the X scripts. X changes these ids.
_FALLBACK_IDS = {
    "SearchTimeline": "Yw6L66Pw54NHKuq4Dp7b4Q",
    "UserByScreenName": "IGgvgiOx4QZndDHuD3x9TQ",
    "UserTweets": "lrMzG9qPQHpqJdP3AbM-bQ",
    "TweetDetail": "nBS-WpgA6ZG0CyNHD517JQ",
}
_ON = """
rweb_video_screen_enabled rweb_cashtags_enabled profile_label_improvements_pcf_label_in_post_enabled
responsive_web_profile_redirect_enabled rweb_tipjar_consumption_enabled creator_subscriptions_tweet_preview_api_enabled
responsive_web_graphql_timeline_navigation_enabled communities_web_enable_tweet_community_results_fetch
c9s_tweet_anatomy_moderator_badge_enabled responsive_web_grok_analyze_post_followups_enabled
rweb_cashtags_composer_attachment_enabled responsive_web_jetfuel_frame responsive_web_grok_share_attachment_enabled
responsive_web_grok_annotations_enabled articles_preview_enabled responsive_web_edit_tweet_api_enabled
graphql_is_translatable_rweb_tweet_is_translatable_enabled view_counts_everywhere_api_enabled
longform_notetweets_consumption_enabled responsive_web_twitter_article_tweet_consumption_enabled
content_disclosure_indicator_enabled content_disclosure_ai_generated_indicator_enabled
responsive_web_grok_analysis_button_from_backend freedom_of_speech_not_reach_fetch_enabled standardized_nudges_misinfo
tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled longform_notetweets_rich_text_read_enabled
longform_notetweets_inline_media_enabled responsive_web_grok_image_annotation_enabled
responsive_web_grok_imagine_annotation_enabled hidden_profile_subscriptions_enabled
responsive_web_graphql_exclude_directive_enabled subscriptions_verification_info_is_identity_verified_enabled
subscriptions_verification_info_verified_since_enabled highlights_tweets_tab_ui_enabled
responsive_web_twitter_article_notes_tab_enabled subscriptions_feature_can_gift_premium
""".split()
_OFF = """
verified_phone_label_enabled responsive_web_graphql_skip_user_profile_image_extensions_enabled
premium_content_api_read_enabled responsive_web_grok_analyze_button_fetch_trends_enabled
responsive_web_grok_show_grok_translated_post post_ctas_fetch_enabled
responsive_web_grok_community_note_auto_translation_is_enabled responsive_web_enhance_cards_enabled
payments_enabled tweet_awards_web_tipping_enabled
""".split()
_FEATURES = {**dict.fromkeys(_ON, True), **dict.fromkeys(_OFF, False)}

# Reads only the scripts that the X page itself loaded from the X script host. No cookies are sent.
_FIND_OPERATION = """async (name) => {
  const own = u => u.startsWith('https://abs.twimg.com/responsive-web/client-web') && u.split('?')[0].endsWith('.js');
  const urls = [...new Set([...document.scripts].map(s => s.src)
    .concat(performance.getEntriesByType('resource').map(r => r.name)).filter(own))].slice(0, 30);
  urls.sort((a, b) => b.includes('/main.') - a.includes('/main.'));
  for (const url of urls) {
    try {
      const text = await (await fetch(url, {credentials: 'omit'})).text();
      const at = text.indexOf('operationName:"' + name + '"');
      if (at >= 0) return text.slice(Math.max(0, at - 400), at + 4000);
    } catch {}
  }
  return null;
}"""


def parse_operation(snippet: str | None, name: str) -> tuple[str, dict]:
    """(query id, features) from a piece of the X script, or the fallback values."""
    near = re.search(rf'queryId:"([A-Za-z0-9_-]+)"[^}}]{{0,400}}?operationName:"{name}"', snippet or "")
    if not near:
        return _FALLBACK_IDS[name], _FEATURES
    switches = re.search(r"featureSwitches:\[([^\]]*)\]", snippet[near.end():])
    names = re.findall(r'"([a-z0-9_]+)"', switches[1]) if switches else []
    return near[1], {n: _FEATURES.get(n, False) for n in names} or _FEATURES


def _call(browser, name: str, variables: dict, *, post: bool = False):
    session = browser.cookies()
    if not session.get("ct0") or not session.get("auth_token"):
        raise ReachError(NEED_LOGIN, "X needs a login. The user must run: safereach login x")
    query_id, features = parse_operation(browser.evaluate(_FIND_OPERATION, name, 60), name)
    headers = {
        "Authorization": "Bearer " + _BEARER.replace("%3D", "="),
        "X-Csrf-Token": session["ct0"],
        "X-Twitter-Auth-Type": "OAuth2Session",
        "X-Twitter-Active-User": "yes",
        "Content-Type": "application/json",
    }
    path = f"/i/api/graphql/{query_id}/{name}"
    if post:
        body = json.dumps({"variables": variables, "features": features, "queryId": query_id})
        reply = browser.fetch("POST", path, headers=headers, body=body)
    else:
        query = urlencode({"variables": json.dumps(variables), "features": json.dumps(features)})
        reply = browser.fetch("GET", f"{path}?{query}", headers=headers)
    if reply["status"] in (400, 404):
        raise ReachError(SITE_CHANGED, f"X {name}: HTTP {reply['status']}. X probably changed this operation")
    return json_reply(reply, f"X {name}")


def _tweet(result) -> dict | None:
    if isinstance(result, dict) and isinstance(result.get("tweet"), dict):
        result = result["tweet"]
    if not isinstance(result, dict) or not str(result.get("rest_id") or "").isdigit():
        return None
    user = dig(result, "core", "user_results", "result") or {}
    old = result.get("legacy") or {}
    return {
        "id": result["rest_id"],
        "author": dig(user, "core", "screen_name") or dig(user, "legacy", "screen_name"),
        "text": dig(result, "note_tweet", "note_tweet_results", "result", "text") or old.get("full_text") or "",
        "created_at": old.get("created_at"),
        "likes": old.get("favorite_count"),
        "reposts": old.get("retweet_count"),
        "replies": old.get("reply_count"),
        "views": dig(result, "views", "count"),
        "reply_to": old.get("in_reply_to_status_id_str"),
        "url": f"https://x.com/i/status/{result['rest_id']}",
    }


def parse_timeline(instructions, limit: int) -> list:
    """All posts in site order. Advertisements and pinned posts are not included."""
    if not isinstance(instructions, list):
        raise ReachError(SITE_CHANGED, "X: the timeline has an unknown format")
    rows, seen = [], set()

    def visit(value):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            if value.get("type") == "TimelinePinEntry" or "promotedMetadata" in value:
                return
            if "tweet_results" in value:
                row = _tweet(dig(value, "tweet_results", "result"))
                if row and row["id"] not in seen:
                    seen.add(row["id"])
                    rows.append(row)
                return
            for item in value.values():
                visit(item)

    visit(instructions)
    return rows[:limit]


def _handle(name: str) -> str:
    name = name.strip().removeprefix("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,15}", name):
        raise ReachError(BAD_INPUT, "Give an X user name, for example OpenAI")
    return name


def search(browser, query: str, limit: int) -> list:
    data = _call(browser, "SearchTimeline", {
        "rawQuery": query, "count": 20, "querySource": "typed_query", "product": "Top"}, post=True)
    return parse_timeline(dig(data, "data", "search_by_raw_query", "search_timeline", "timeline", "instructions"), limit)


def _user(browser, name: str) -> dict:
    data = _call(browser, "UserByScreenName", {"screen_name": _handle(name), "withSafetyModeUserFields": True})
    user = dig(data, "data", "user", "result")
    if not isinstance(user, dict) or not user.get("rest_id"):
        raise ReachError(NOT_FOUND, "X: there is no such user, or the account is not available")
    return user


def profile(browser, name: str) -> list:
    user = _user(browser, name)
    old, core = user.get("legacy") or {}, user.get("core") or {}
    handle = core.get("screen_name") or old.get("screen_name") or _handle(name)
    return [{
        "username": handle,
        "name": core.get("name") or old.get("name"),
        "bio": dig(user, "profile_bio", "description") or old.get("description"),
        "location": dig(user, "location", "location") or old.get("location"),
        "followers": dig(user, "relationship_counts", "followers") or old.get("followers_count"),
        "following": dig(user, "relationship_counts", "following") or old.get("friends_count"),
        "posts": dig(user, "tweet_counts", "tweets") or old.get("statuses_count"),
        "created_at": core.get("created_at") or old.get("created_at"),
        "url": f"https://x.com/{handle}",
    }]


def posts(browser, name: str, limit: int) -> list:
    user = _user(browser, name)
    data = _call(browser, "UserTweets", {
        "userId": user["rest_id"], "count": 20, "includePromotedContent": False,
        "withQuickPromoteEligibilityTweetFields": True, "withVoice": True})
    result = dig(data, "data", "user", "result") or {}
    timeline = dig(result, "timeline_v2", "timeline") or dig(result, "timeline", "timeline")
    return parse_timeline(dig(timeline, "instructions"), limit)


def post_id(target: str) -> str:
    target = target.strip()
    if re.fullmatch(r"[0-9]{1,20}", target):
        return target
    parts = urlsplit(target)
    match = re.match(r"/[^/]+/status/([0-9]{1,20})(?:/|$)", parts.path)
    if parts.scheme == "https" and parts.hostname in ("x.com", "www.x.com", "twitter.com", "www.twitter.com") and match:
        return match[1]
    raise ReachError(BAD_INPUT, "Give an X post link or a post id")


def thread(browser, target: str, limit: int) -> list:
    data = _call(browser, "TweetDetail", {
        "focalTweetId": post_id(target), "referrer": "tweet", "with_rux_injections": False,
        "includePromotedContent": False, "rankingMode": "Relevance", "withCommunity": True,
        "withQuickPromoteEligibilityTweetFields": True, "withBirdwatchNotes": True, "withVoice": True})
    return parse_timeline(dig(data, "data", "threaded_conversation_with_injections_v2", "instructions"), limit)

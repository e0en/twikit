## Python 3.15 fork

This branch uses QuickJS on Python 3.14 and newer. Earlier versions keep
Js2Py. Install this branch and run the offline checks from the repository root.

```sh
uv run --python 3.15 --with . python -m unittest discover -s tests
```

An X sign-in page during initialization raises `Unauthorized`. A failed
initialization leaves the client ready for a later attempt. Bookmark and like
removals raise `TwitterException` on GraphQL errors even with HTTP 200.
To confirm a change, fetch the same post again and require the corresponding
`bookmarked` or `favorited` flag to be explicitly `False`. Missing flags
return `None` and leave the outcome unknown.

### Reading signed-in History

With a signed-in client, use the read-only History pages for a first-page snapshot.

```python
bookmarks = await client.get_history("bookmarks", count=5)
likes = await client.get_history("likes", count=5)
```

When X omits transaction metadata during initialization, `get_bookmarks()`
and `get_user_tweets(user_id, "Likes")` can also return this snapshot. Likes
require a matching signed-in user ID. Folder queries, continuation requests,
and delegated accounts do not use the fallback. Authentication and rate limit
errors propagate to the caller.

Without a browser, History returns only the first page. An empty `next()` on
that snapshot does not establish that the account has no older posts.

### Reading subsequent pages with Firefox

Install the `firefox` extra (Python 3.9+) and use a running Firefox with
WebDriver BiDi enabled at `ws://127.0.0.1:9222/session`. Keep a signed-in X
tab open. Firefox supplies the account for these reads. Session cookies stay
in Firefox. Each context opens its own temporary tab and closes it on exit.

```sh
uv pip install '.[firefox]'
```

```python
import asyncio
from twikit import Client
from twikit.firefox import FirefoxHistory


async def main():
    client = Client()
    async with client.http:
        for source in ("bookmarks", "likes"):
            if source == "likes":
                await asyncio.sleep(15)
            async with FirefoxHistory() as browser:
                page = await client.get_history(source, count=20, browser=browser)
                print(source, len(page))
                second = await page.next()
                print(source, len(second))


asyncio.run(main())
```

Consume each result once, in order, inside the context. `count` caps the number
of posts returned per call. Smaller calls drain buffered posts before Firefox
scrolls again. Use `await page.next()` until it returns an empty result. The
browser matches the exact cursor and timeline and waits at least 15 seconds
between scrolls. HTTP 429, repeated cursors and missing responses raise errors.

> [!NOTE]
> https://github.com/d60/twitter_login (under development)

<img src="https://i.imgur.com/iJe6rsZ.png"  width="500">



![Number of GitHub stars](https://img.shields.io/github/stars/d60/twikit)
![GitHub commit activity](https://img.shields.io/github/commit-activity/m/d60/twikit)
![Version](https://img.shields.io/pypi/v/twikit?label=PyPI)
[![Tweet](https://img.shields.io/twitter/url/http/shields.io.svg?style=social)](https://twitter.com/intent/tweet?text=Create%20your%20own%20Twitter%20bot%20for%20free%20with%20%22Twikit%22!%20%23python%20%23twitter%20%23twikit%20%23programming%20%23github%20%23bot&url=https%3A%2F%2Fgithub.com%2Fd60%2Ftwikit)
[![Discord](https://img.shields.io/badge/Discord-%235865F2.svg?style=for-the-badge&logo=discord&logoColor=white)](https://discord.gg/nCrByrr8cX)
[![BuyMeACoffee](https://img.shields.io/badge/-buy_me_a%C2%A0coffee-gray?logo=buy-me-a-coffee)](https://www.buymeacoffee.com/d60py)

[[日本語](https://github.com/d60/twikit/blob/main/README-ja.md)]
[[中文](https://github.com/d60/twikit/blob/main/README-zh.md)]


# Twikit <img height="35"  src="https://i.imgur.com/9HSdIl4.png"  valign="bottom">

A Simple Twitter API Scraper

You can use functions such as posting or searching for tweets without an API key using this library.

- [Documentation (English)](https://twikit.readthedocs.io/en/latest/twikit.html)


🔵 [Discord](https://discord.gg/nCrByrr8cX)

> [!NOTE]
> Released twikit_grok an extension for using Grok AI with Twikit.  
> For more details, visit: https://github.com/d60/twikit_grok.




## Features

### No API Key Required

This library uses scraping and does not require an API key.

### Free

This library is free to use.


## Functionality

By using Twikit, you can access functionalities such as the following:

-  Create tweets

-  Search tweets

-  Retrieve trending topics

- etc...



## Installing

```bash

pip install twikit

```



## Quick Example

**Define a client and log in to the account.**

```python
import asyncio
from twikit import Client

USERNAME = 'example_user'
EMAIL = 'email@example.com'
PASSWORD = 'password0000'

# Initialize client
client = Client('en-US')

async def main():
    await client.login(
        auth_info_1=USERNAME,
        auth_info_2=EMAIL,
        password=PASSWORD,
        cookies_file='cookies.json'
    )

asyncio.run(main())
```

**Create a tweet with media attached.**

```python
# Upload media files and obtain media_ids
media_ids = [
    await client.upload_media('media1.jpg'),
    await client.upload_media('media2.jpg')
]

# Create a tweet with the provided text and attached media
await client.create_tweet(
    text='Example Tweet',
    media_ids=media_ids
)

```

**Search the latest tweets based on a keyword**
```python
tweets = await client.search_tweet('python', 'Latest')

for tweet in tweets:
    print(
        tweet.user.name,
        tweet.text,
        tweet.created_at
    )
```

**Retrieve user tweets**
```python
tweets = await client.get_user_tweets('123456', 'Tweets')

for tweet in tweets:
    print(tweet.text)
```

**Send a dm**
```python
await client.send_dm('123456789', 'Hello')
```

**Get trends**
```python
await client.get_trends('trending')
```

More Examples: [examples](https://github.com/d60/twikit/tree/main/examples) <br>

## Contributing

If you encounter any bugs or issues, please report them on [issues](https://github.com/d60/twikit/issues).


If you find this library useful, consider starring this repository⭐️

"""Home feed."""

from blog.repos import PostRepo, UserRepo


def build_feed(posts: PostRepo, users: UserRepo, limit: int = 200) -> list[dict]:
    """The newest posts with their author's display name."""
    feed = []
    for post in posts.newest(limit):
        author = users.get(post["author_id"])
        feed.append(
            {
                "id": post["id"],
                "title": post["title"],
                "author": author["display_name"] if author else "deleted user",
            }
        )
    return feed

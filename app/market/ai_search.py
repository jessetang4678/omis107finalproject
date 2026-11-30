"""AI search: a shopper describes what they want and Claude picks the closest listings.

Flow for POST /marketplace/ai-search:
1. Check the rate limit (searches by this user in the last hour, from ai_searches).
2. Take the newest active listings as candidates.
3. Ask Claude (app.ai.rank_listings) for up to 3 matches with a reason each.
4. Keep only IDs that were among the candidates and are still active, in Claude's order.
5. Log the search, then show the results.
"""
from datetime import timedelta

from flask import current_app, render_template
from flask_login import current_user

from app import ai, db
from app.decorators import role_chosen_required
from app.market import market_bp as bp
from app.market.ai_models import AISearch, AISearchStatus
from app.market.forms import AISearchForm
from app.market.models import Listing, ListingStatus, utcnow


def searches_left(user_id):
    limit = current_app.config["AI_SEARCHES_PER_HOUR"]
    since = utcnow() - timedelta(hours=1)
    used = AISearch.query.filter(AISearch.user_id == user_id, AISearch.created_at >= since).count()
    return max(limit - used, 0)


def _run_search(query):
    """Return (results, error). results is a list of (listing, reason)."""
    candidates = (
        Listing.query.filter_by(status=ListingStatus.ACTIVE)
        .order_by(Listing.created_at.desc(), Listing.id.desc())
        .limit(current_app.config["AI_SEARCH_MAX_CANDIDATES"])
        .all()
    )
    by_id = {listing.id: listing for listing in candidates}

    try:
        ranked = ai.rank_listings(query, candidates)
    except ai.AIUnavailable as e:
        current_app.logger.warning("AI search failed: %s", e)
        db.session.add(AISearch(user_id=current_user.id, request_text=query, status=AISearchStatus.FAILED))
        db.session.commit()
        return [], "AI search is unavailable right now. Try again in a minute, or use the regular search."

    # Never trust IDs from the model: keep only listings we sent, once each,
    # and re-check they're still active in case one sold during the search.
    still_active = {
        listing.id
        for listing in Listing.query.filter(
            Listing.id.in_(list(by_id)), Listing.status == ListingStatus.ACTIVE
        )
    }
    results, seen = [], set()
    for listing_id, reason in ranked:
        if listing_id in by_id and listing_id in still_active and listing_id not in seen:
            seen.add(listing_id)
            results.append((by_id[listing_id], reason))

    db.session.add(
        AISearch(user_id=current_user.id, request_text=query, status=AISearchStatus.OK, result_count=len(results))
    )
    db.session.commit()
    return results, None


@bp.route("/marketplace/ai-search", methods=["GET", "POST"])
@role_chosen_required
def ai_search():
    form = AISearchForm()
    results, error, searched = [], None, False

    if form.validate_on_submit():
        if searches_left(current_user.id) == 0:
            limit = current_app.config["AI_SEARCHES_PER_HOUR"]
            error = f"You've used all {limit} AI searches for this hour. Try again later, or use the regular search."
        else:
            results, error = _run_search(form.query.data)
            searched = error is None

    return render_template(
        "market/ai_search.html",
        form=form,
        results=results,
        error=error,
        searched=searched,
        searches_left=searches_left(current_user.id),
    )

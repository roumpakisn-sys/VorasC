"""Read changing tables by immutable primary key, not shifting offsets."""


def read_id_pages(query_factory, page_size):
    rows = []
    seen = set()
    cursor = None
    while True:
        query = query_factory().order("id")
        if cursor is not None:
            query = query.gt("id", cursor)
        page = query.range(0, page_size - 1).execute().data
        if not isinstance(page, list):
            raise ValueError("Invalid paginated response")
        for row in page:
            if not isinstance(row, dict) or row.get("id") is None or str(row["id"]) in seen:
                raise ValueError("Missing or repeated pagination key")
            seen.add(str(row["id"]))
        rows.extend(page)
        if len(page) < page_size:
            return rows
        cursor = page[-1]["id"]

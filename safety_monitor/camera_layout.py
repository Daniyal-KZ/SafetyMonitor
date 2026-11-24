"""Camera wall geometry in logical pixels, independent of UI scaling."""


def page_capacity(count: int, layout: str) -> int:
    if layout != 'auto':
        return int(layout)
    return next((size for size in (1, 2, 4, 9) if count <= size), 9)


def tile_rectangles(width, height, capacity, chrome=52, gap=8):
    """Fit a centered grid of 16:9 viewports without cropping or scrolling."""
    width, height = max(1, width), max(1, height)
    columns, rows = {1: (1, 1), 2: (2, 1), 4: (2, 2), 9: (3, 3)}[capacity]

    def fit(cols, rows):
        cell_width = max(1, (width - gap * (cols + 1)) / cols)
        cell_height = max(1, (height - gap * (rows + 1)) / rows)
        tile_width = min(cell_width, max(1, cell_height - chrome) * 16 / 9 + 2, 962)
        return tile_width, max(1, tile_width - 2) * 9 / 16 + chrome

    tile_width, tile_height = fit(columns, rows)
    if capacity == 2:
        stacked_width, stacked_height = fit(1, 2)
        if stacked_width > tile_width:
            columns, rows = 1, 2
            tile_width, tile_height = stacked_width, stacked_height
    left = (width - columns * tile_width - (columns - 1) * gap) / 2
    top = (height - rows * tile_height - (rows - 1) * gap) / 2
    return [(round(left + column * (tile_width + gap)), round(top + row * (tile_height + gap)),
             max(1, round(tile_width)), max(1, round(tile_height)))
            for row in range(rows) for column in range(columns)]

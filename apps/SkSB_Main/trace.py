# trace.py
"""The tree behind the Trace tab: work order -> unit -> component -> test result.

This module holds the shape of the tree and nothing else: no Qt, no connection of
its own. `load_children(node, queries)` is handed the app's database module (or a
stand-in with the same read functions) and returns a node's children, so the tree
that the tab shows can be tested without a database.

A node is a plain dict:

    kind        NODE_WORK_ORDER / NODE_ITEM / NODE_GROUP / NODE_TRANSFER /
                NODE_RESULT / NODE_DETAIL
    type        the first column (Work order, Product, Battery, BS, Weld, ...)
    model       the model id
    name        the model name
    serial      the serial (or the work order id, or a weld number)
    info        the last column
    expandable  whether expanding it loads children

and, to load its children, whichever of work_order_id / item_id / item_kind /
serial_key / station / result_id applies. Anything else a node carries (an image
size, so the tab can open the picture) rides along untouched.
"""

KIND_PRODUCT = 'product'
KIND_BATTERY = 'battery'
KIND_PART = 'part'

NODE_WORK_ORDER = 'work_order'
NODE_ITEM = 'item'
NODE_GROUP = 'group'
NODE_TRANSFER = 'transfer'
NODE_RESULT = 'result'
NODE_DETAIL = 'detail'

# The station results a battery, a part and a unit carry. BS/PC/WD test the
# battery itself, before it goes into anything; FT tests a PCBA part on its own
# and the assembled unit; HP tests the assembled unit.
BATTERY_STATIONS = ('BS', 'PC', 'WD')
PRODUCT_STATIONS = ('FT', 'HP')

ITEM_TYPE = {KIND_PRODUCT: 'Product', KIND_BATTERY: 'Battery', KIND_PART: 'Part'}

# A list node stops here; see the truncation note below.
MAX_CHILDREN = 2000


# --------------------------------------------------------------------------- #
# small formatters
# --------------------------------------------------------------------------- #

def _when_by(when, who):
    """'2026-10-07 11:21 by Alice' from a timestamp and an employee name."""
    if when is None:
        return ''
    text = when.strftime('%Y-%m-%d %H:%M')
    return f'{text} by {who}' if who else text


def _registered(when, who):
    """'registered 2026-10-07 11:21 by Alice' (or just 'registered' with no time)."""
    text = _when_by(when, who)
    return f'registered {text}' if text else 'registered'


def _installed(when, who):
    """'installed 2026-10-07 11:21 by Alice' for a component's composition row."""
    text = _when_by(when, who)
    return f'installed {text}' if text else 'installed'


def _summary(parts, when, who):
    """Join the facts of a result, then the time and operator in brackets."""
    text = ', '.join(part for part in parts if part)
    stamp = _when_by(when, who)
    if text and stamp:
        return f'{text} ({stamp})'
    return text or stamp


def _num(value):
    """A numeric column as a short string ('3.2983'); blank when NULL."""
    if value is None:
        return ''
    return f'{float(value):g}'


def _verdict(passed):
    """PASS / FAIL, blank for a step the tester gave no verdict on."""
    if passed is None:
        return ''
    return 'PASS' if passed else 'FAIL'


# --------------------------------------------------------------------------- #
# node builders
# --------------------------------------------------------------------------- #

def work_order_node(work_order_id, model_id, name, status):
    """Root row for one work order; info carries its status."""
    return {'kind': NODE_WORK_ORDER, 'type': 'Work order',
            'model': model_id or '', 'name': name or '',
            'serial': work_order_id, 'info': status or '',
            'work_order_id': work_order_id, 'expandable': True}


def group_node():
    """The one root that catches everything not under a work order."""
    return {'kind': NODE_GROUP, 'type': '(not built into a unit)',
            'model': '', 'name': '', 'serial': '',
            'info': 'items with no work order, not fitted into any unit',
            'expandable': True}


def transfer_node(work_order_id, destination, rows):
    """A row holding the work order's items that now sit inside a unit of another
    work order (or of none), so they are not lost when they leave home.

    The rows ride on the node: they were read to group them by destination, so
    expanding this row must not read them a second time.
    """
    if destination:
        label = f'Assembled in {destination}'
        info = f'{len(rows)} items fitted into units of that work order'
    else:
        label = 'Assembled in (no work order)'
        info = f'{len(rows)} items fitted into units with no work order'
    return {'kind': NODE_TRANSFER, 'type': label, 'model': '', 'name': '',
            'serial': '', 'info': info, 'work_order_id': work_order_id,
            'destination': destination, 'rows': rows, 'expandable': True}


def item_node(item_id, serial, model_id, name, kind, info, nested=False):
    """One physical thing: a unit, a battery, a part.

    `nested` marks a component, so a product that is inside another product reads
    as a sub-assembly rather than as another finished unit.
    """
    label = ITEM_TYPE.get(kind, kind)
    if nested and kind == KIND_PRODUCT:
        label = 'Sub-product'
    return {'kind': NODE_ITEM, 'type': label,
            'model': model_id or '', 'name': name or '',
            'serial': serial, 'info': info,
            'item_id': item_id, 'item_kind': kind, 'serial_key': serial,
            # a raw part carries its own FT runs, so every item kind can expand
            'expandable': True}


def result_node(station, result_id, serial, info, expandable, **extra):
    """Row for one station result; **extra carries anything the tab needs (image_size)."""
    node = {'kind': NODE_RESULT, 'type': station, 'model': '', 'name': '',
            'serial': serial, 'info': info, 'station': station,
            'result_id': result_id, 'serial_key': serial,
            'expandable': expandable}
    node.update(extra)
    return node


def node_key(node):
    """A stable identity for one tree row, so a refresh can expand the same paths again."""
    kind = node.get('kind')
    if kind == NODE_WORK_ORDER:
        return ('work_order', node.get('work_order_id'))
    if kind == NODE_ITEM:
        return ('item', node.get('item_id'))
    if kind == NODE_GROUP:
        return ('group',)
    if kind == NODE_TRANSFER:
        return ('transfer', node.get('work_order_id'), node.get('destination'))
    if kind == NODE_RESULT:
        return ('result', node.get('station'), node.get('result_id'))
    return ('detail', node.get('type'), node.get('serial'), node.get('info'))


def detail_node(type_label, serial, info, image_result_id=None):
    """Leaf row: one BS cell, weld, FT/HP step, or the PC image entry.

    image_result_id is set on the PC image row so a double-click can open the picture.
    """
    node = {'kind': NODE_DETAIL, 'type': type_label, 'model': '', 'name': '',
            'serial': serial, 'info': info, 'expandable': False}
    if image_result_id is not None:
        node['image_result_id'] = image_result_id
    return node


def _truncated(children, rows):
    """Add a note when a list was cut off, so the view never silently hides rows."""
    if len(rows) > MAX_CHILDREN:
        children.append(detail_node(f'(showing first {MAX_CHILDREN})', '', ''))
    return children


# --------------------------------------------------------------------------- #
# children
# --------------------------------------------------------------------------- #

def load_children(node, queries):
    """The child nodes of a node, read through `queries` (the database module)."""
    kind = node.get('kind')
    if kind == NODE_WORK_ORDER:
        return _work_order_children(node, queries)
    if kind == NODE_ITEM:
        return _item_children(node, queries)
    if kind == NODE_GROUP:
        return _unbuilt_children(queries)
    if kind == NODE_TRANSFER:
        return _transfer_children(node)
    if kind == NODE_RESULT:
        return _result_children(node, queries)
    return []


def _work_order_children(node, queries):
    """A work order's own unfitted items, then the 'Assembled in ...' rows for items
    that were moved into units of another work order."""
    rows = queries.fetch_work_order_units(node['work_order_id'], MAX_CHILDREN + 1)
    # The kind comes from the model, not from the row being under a work order: a
    # battery BS registered against it must expand as a battery, not as a unit.
    children = [item_node(item_id, serial, model_id, name, kind,
                          _registered(when, who))
                for item_id, serial, model_id, name, kind, when, who
                in rows[:MAX_CHILDREN]]
    transfers = queries.fetch_work_order_transfers(node['work_order_id'],
                                                   MAX_CHILDREN + 1)
    children.extend(_transfer_nodes(node['work_order_id'], transfers))
    return _truncated(children, rows + transfers)


def _transfer_nodes(work_order_id, rows):
    """One row per destination work order, in id order, the no-work-order bucket
    last: the rows come back sorted by item serial, which says nothing about where
    the item went."""
    by_destination = {}
    for row in rows:
        by_destination.setdefault(row[8], []).append(row)
    return [transfer_node(work_order_id, destination, by_destination[destination])
            for destination in sorted(
                by_destination,
                key=lambda destination: (destination is None, destination or ''))]


def _unbuilt_children(queries):
    """Children of the '(not built into a unit)' group: items with no work order
    and no live parent."""
    rows = queries.fetch_unbuilt_items(MAX_CHILDREN + 1)
    children = [item_node(item_id, serial, model_id, name, kind,
                          _registered(when, who))
                for item_id, serial, model_id, name, kind, when, who
                in rows[:MAX_CHILDREN]]
    return _truncated(children, rows)


def _transfer_children(node):
    """The items the transfer row holds, each reading where it now sits."""
    rows = node['rows']
    children = [item_node(item_id, serial, model_id, name, kind,
                          f'{_registered(when, who)}, inside {top_serial}')
                for item_id, serial, model_id, name, kind, when, who, top_serial, _
                in rows[:MAX_CHILDREN]]
    return _truncated(children, rows)


def _item_children(node, queries):
    """Children of an item: a product lists its fitted components then its own test
    results, a battery its BS/PC/WD results, a part its FT runs."""
    children = []
    if node['item_kind'] == KIND_PRODUCT:
        for item_id, kind, model_id, name, serial, when, who in \
                queries.fetch_components(node['item_id']):
            children.append(item_node(item_id, serial, model_id, name, kind,
                                      _installed(when, who), nested=True))
        children.extend(_product_results(node['item_id'], node['serial_key'], queries))
    elif node['item_kind'] == KIND_BATTERY:
        children.extend(_battery_results(node['serial_key'], queries))
    elif node['item_kind'] == KIND_PART:
        # a part carries no battery stations; only a PCBA has been through FT
        children.extend(_ft_results(node['item_id'], node['serial_key'], queries))
    return children


def _battery_results(serial, queries):
    """The battery's own stations: BS (sorting), PC (polarity), WD (welding)."""
    out = []
    row = queries.fetch_bs_result(serial)
    if row is not None:
        result_id, who, when, high, low, mean, resistance, has_cells = row
        if has_cells:
            info = _summary([f'voltage mean {_num(mean)} '
                             f'(min {_num(low)}, max {_num(high)})',
                             f'resistance mean {_num(resistance)}'], when, who)
        else:
            info = _summary(['no per-cell values; the row itself is the move '
                             'through BS'], when, who)
        out.append(result_node('BS', result_id, serial, info,
                               expandable=bool(has_cells)))

    row = queries.fetch_pc_result(serial)
    if row is not None:
        result_id, who, when, force_pass, image_size = row
        parts = ['force pass' if force_pass else 'pass']
        if image_size:
            parts.append(f'image {image_size} bytes')
        out.append(result_node('PC', result_id, serial, _summary(parts, when, who),
                               expandable=bool(image_size),
                               image_size=image_size))

    row = queries.fetch_wd_result(serial)
    if row is not None:
        result_id, who, when, passed, welds = row
        info = _summary([_verdict(passed), f'{welds} welds'], when, who)
        out.append(result_node('WD', result_id, serial, info,
                               expandable=bool(welds)))
    return out


def _product_results(item_id, serial, queries):
    """The unit's own stations: FT (functional) and HP (HiPot), each run anyway a
    unit can be tested more than once. FT hangs off the item row (its tester's
    serial is not always the one the item carries), HP off the serial."""
    return _ft_results(item_id, serial, queries) + _hp_results(serial, queries)


def _ft_results(item_id, serial, queries):
    """FT runs on one item, read by item.id: a PCBA part reads its own runs here
    just as an assembled unit does. The label carries the test_type, so Functional,
    Final_First and Final_Second runs are told apart; the station stays FT so the
    node still expands into its step details."""
    out = []
    for result_id, who, when, passed, test_type in queries.fetch_ft_results(item_id):
        node = result_node('FT', result_id, serial,
                           _summary([_verdict(passed)], when, who),
                           expandable=True)
        if test_type:
            node['type'] = f'FT - {test_type}'
        out.append(node)
    return out


def _hp_results(serial, queries):
    """HP runs on one product, read by the serial the unit carries."""
    return [result_node('HP', result_id, serial,
                        _summary([_verdict(passed)], when, who),
                        expandable=True)
            for result_id, who, when, passed in queries.fetch_hp_results(serial)]


def _result_children(node, queries):
    """Children of a station result: one row per BS cell, WD weld, FT/HP step, or the
    single image row of a PC check."""
    station = node['station']
    if station == 'BS':
        row = queries.fetch_bs_cells(node['result_id'])
        if row is None:
            return []
        voltage, resistance = row
        children = []
        for index, (volts, ohms) in enumerate(
                zip(voltage or [], resistance or []), start=1):
            children.append(detail_node(
                'BS cell', str(index),
                f'voltage {_num(volts)}, resistance {_num(ohms)}'))
        return children

    if station == 'PC':
        size = node.get('image_size')
        if not size:
            return []
        return [detail_node('Image', '', f'{size} bytes - double-click to view',
                            image_result_id=node['result_id'])]

    if station == 'WD':
        return [detail_node('Weld', wd_num,
                            _weld_info(location, result, peak, resistance,
                                       x, y, z, r))
                for wd_num, location, result, peak, resistance, x, y, z, r
                in queries.fetch_wd_details(node['result_id'])]

    if station == 'FT':
        return [detail_node('FT step', str(step), _ft_info(device, action, result))
                for step, device, action, result
                in queries.fetch_ft_details(node['result_id'])]

    if station == 'HP':
        return [detail_node('HP step', str(step), _hp_info(kind, set_value,
                                                           measured, test_time,
                                                           passed))
                for step, kind, set_value, measured, test_time, passed
                in queries.fetch_hp_details(node['result_id'])]
    return []


def _weld_info(location, result, peak, resistance, x, y, z, r):
    """One weld detail row: location, result, peak current, resistance and coordinates."""
    text = ' '.join(part for part in (location, result) if part)
    return (f'{text} peak {_num(peak)} kA, {_num(resistance)} mohm '
            f'at ({_num(x)}, {_num(y)}, {_num(z)}, {_num(r)})')


def _ft_info(device, action, result):
    """One FT step row: the device, what it did and the step's verdict."""
    return ' '.join(str(part) for part in (device, action, result) if part)


def _hp_info(kind, set_value, measured, test_time, passed):
    """One HP step row: test kind, set and measured value, test time and verdict."""
    return (f'{kind}: set {_num(set_value)}, measured {_num(measured)}, '
            f'{_num(test_time)} s, {_verdict(passed)}')

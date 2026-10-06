# welding.py
"""Turns one exported Excel file into the rows that get stored."""
import pandas as pd

# Column names of the exported Excel (order must match the file, 19 columns)
COLUMNS = [
    'Welding_Location', 'X_Coordinate', 'Y_Coordinate', 'Z_Coordinate', 'R_Coordinate',
    'Welding_Time', 'Model_Number', 'Data_Type', 'Standard_Number', 'Power_Code',
    'Peak_Current_KA', 'Average_Current_KA', 'Peak_Voltage_V', 'Average_Voltage_V',
    'Power_KW', 'Resistance_mO', 'Pressure_1_N', 'Pressure_2_N', 'Result',
]

# Every welding position is welded twice per side, so it reports four seals:
# L1, L2, R1, R2. This is what the numbering below produces.
SEALS_PER_POSITION = 4
_SIDES = ('L', 'R')
_SEALS_PER_SIDE = SEALS_PER_POSITION // len(_SIDES)


def expected_welding_numbers(positions):
    """The welding numbers a unit must report for the given layout positions.

    Mirrors the numbering built by process_excel: <position:02d><side><sequence>,
    four seals per position. Comparing a unit's actual numbers against this set
    catches a missing position, a missing seal or a duplicated one, which the row
    count alone cannot.
    """
    return {
        f'{position:02d}{side}{seq}'
        for position in range(1, len(positions) + 1)
        for side in _SIDES
        for seq in range(1, _SEALS_PER_SIDE + 1)
    }


def read_export(filepath):
    """Read one exported Excel file and give its columns the internal names."""
    df = pd.read_excel(filepath)
    df = df.dropna(axis=1)

    if len(df.columns) != len(COLUMNS):
        raise ValueError(
            f'column count mismatch: the file has {len(df.columns)} columns, '
            f'{len(COLUMNS)} expected. Actual columns = {list(df.columns)}'
        )
    df.columns = COLUMNS
    return df


def match_groups(df, units):
    """Label every row with the "<group>-<position>" whose rectangle contains it.

    Purely geometric. A row outside every rectangle keeps None and is dropped later
    on. products.py rejects overlapping rectangles, so at most one of them can claim
    a given row.
    """
    grouped = pd.Series(None, index=df.index, dtype=object)
    for group_idx, group in enumerate(units, start=1):          # 1..N groups
        for position_idx, ((y_min, y_max), (z_min, z_max)) in enumerate(group, start=1):
            mask = (
                (df['Y_Coordinate'] >= y_min) & (df['Y_Coordinate'] <= y_max) &
                (df['Z_Coordinate'] >= z_min) & (df['Z_Coordinate'] <= z_max)
            )
            grouped.loc[mask] = f'{group_idx}-{position_idx}'
    return grouped


def assign_units(grouped, serials):
    """Hand each serial number to the group the file shows it was welded in.

    One welding pass carries more than one battery pack, and a run may cover a single
    pack, which can sit in any slot of the fixture. Which group a pack is in is
    therefore read from the file - the groups that report rows, in group order - and
    not from the order the serial numbers were typed in.

    A file that does not describe exactly the declared packs is refused instead of
    writing the ones that happen to line up, because a silently dropped battery pack
    is not recoverable.

    grouped: the group label per row, None for rows that matched no rectangle.
    Returns {group_idx: serial}.
    """
    occupied = sorted({int(label.split('-')[0]) for label in grouped.dropna()})

    if not occupied:
        raise ValueError('no row matches any welding position of this product layout')
    if len(occupied) > len(serials):
        raise ValueError(
            f'the file holds data for {len(occupied)} battery packs (groups '
            f'{", ".join(str(g) for g in occupied)}) but only {len(serials)} serial '
            f'number(s) were entered'
        )
    if len(occupied) < len(serials):
        raise ValueError(
            f'{len(serials)} serial numbers were entered but the file holds data for '
            f'{len(occupied)} battery pack(s) (group(s) '
            f'{", ".join(str(g) for g in occupied)}); clear the extra serial number(s)'
        )
    return dict(zip(occupied, serials))


# One file can complain about hundreds of positions; report the first few.
MAX_REPORTED_OUTSIDE = 5


def outside_positions(df, grouped):
    """The rows that fall outside every welding position, as (count, [(y, z), ...]).

    A row that belongs to no position means the export and the layout do not describe
    the same fixture: either a stray row (a setup weld, a move to home) or a layout
    whose rectangles sit slightly off. Reporting how many rows and where they were is
    what tells the two apart, which is the difference between adjusting the layout
    file and ignoring one odd row.
    """
    outside = grouped.isna()
    sample = [(df.at[index, 'Y_Coordinate'], df.at[index, 'Z_Coordinate'])
              for index in df.index[outside][:MAX_REPORTED_OUTSIDE]]
    return int(outside.sum()), sample


def check_positions(df, grouped):
    """Refuse a file in which any row fell outside every welding position."""
    count, sample = outside_positions(df, grouped)
    if not count:
        return
    where = ', '.join(f'Y={y} Z={z}' for y, z in sample)
    more = f' (first {len(sample)} of them)' if count > len(sample) else ''
    raise ValueError(f'{count} row(s) do not fall inside any welding position of this '
                     f'product layout{more}: {where}')


def check_complete(df, assignment, units):
    """Refuse a file in which any of the declared packs is missing welding data.

    Completeness is a comparison of welding numbers, not of row counts: the numbering
    carries a sequence per position and side, so a position reported three times shows
    up as an unexpected "...3" just as a position reported once shows up as an absent
    "...2". Every declared pack has to be complete - a file that is good for one pack
    and short for the other is not good for the batch.
    """
    complaints = []
    for group_idx, serial in assignment.items():
        reported = set(df.loc[df['Model_Number'] == serial, 'Welding_Number'])
        expected = expected_welding_numbers(units[group_idx - 1])
        missing = sorted(expected - reported)
        unexpected = sorted(reported - expected)
        if missing or unexpected:
            complaints.append(
                f'{serial}: missing {", ".join(missing) or "nothing"}, '
                f'unexpected {", ".join(unexpected) or "nothing"}')
    if complaints:
        raise ValueError('no complete battery pack in this file - ' + ' | '.join(complaints))


# The schema accepts exactly these two verdicts per weld (check constraint
# ck_wd_detail_result), and insists on a position and a time for every row.
RESULTS = ('OK', 'NG')
REQUIRED_COLUMNS = ('Welding_Location', 'Welding_Time', 'X_Coordinate', 'Y_Coordinate',
                    'Z_Coordinate', 'R_Coordinate', 'Result')


def _blank(column):
    """Where the column holds nothing a database would take."""
    return column.isna() | (column.astype(str).str.strip() == '')


def check_row_contents(df):
    """Refuse a file whose rows carry something the database will not take.

    The result has to be one of the two verdicts the schema allows, and the position
    and time of a weld are not optional. Left to the database, a violation of either
    surfaces while writing, as a constraint error that says nothing about which row was
    wrong; checked here, the file is refused whole, before anything is stored, exactly
    like every other check.
    """
    missing = [column for column in REQUIRED_COLUMNS if _blank(df[column]).any()]
    if missing:
        raise ValueError('a weld row is missing something the database insists on: '
                         + ', '.join(f'{column} in {int(_blank(df[column]).sum())} row(s)'
                                     for column in missing))

    # Only case and stray spaces are forgiven; a genuinely different word is a change
    # in what the machine reports and has to be looked at, not guessed at.
    df['Result'] = df['Result'].astype(str).str.strip().str.upper()
    unexpected = sorted(set(df['Result']) - set(RESULTS))
    if unexpected:
        raise ValueError(f'a welding result is not {" or ".join(RESULTS)}: '
                         + ', '.join(repr(value) for value in unexpected[:5]))


def process_frame(df, units, serials):
    """Match, check, assign and number the rows of one already-read export.

    Every check that can refuse the file happens here, before anything is written, so
    a refused batch leaves no trace in the database at all.

    Returns (df, {group_idx: serial}). The parameters of the run itself, such as
    EmployeeID, are attached by process_excel, not here.
    """
    check_row_contents(df)

    grouped = match_groups(df, units)
    check_positions(df, grouped)
    assignment = assign_units(grouped, serials)

    df['Model_Number'] = [assignment[int(label.split('-')[0])] for label in grouped]

    # Drop the "<group>-" prefix, keep only the position number inside the group, and
    # add the sequence of that position within its side. Every row has a position here:
    # a row without one was refused above.
    df['Welding_Number'] = (grouped.str.split('-').str[-1].str.zfill(2)
                            + df['Welding_Location'].astype(str).str[0])
    seq = df.groupby(['Model_Number', 'Welding_Number']).cumcount() + 1
    df['Welding_Number'] = df['Welding_Number'].astype(str) + seq.astype(str)

    check_complete(df, assignment, units)
    return df, assignment


def process_excel(filepath, params, units):
    """
    Read one Excel file and return (processed DataFrame, {group_idx: serial}).

    params: {'serials': [serial of pack 1, ...], 'employee_id'}
    Fewer serial numbers than the layout has groups is allowed: that is a run that
    welded a single battery pack, and assign_units works out which group it was.
    """
    if not units or not any(units):
        raise ValueError('the current product has no usable layout, '
                         'check the "units" field of products/*.json')

    serials = params['serials']
    if not serials:
        raise ValueError('no serial number was entered')
    if len(serials) > len(units):
        raise ValueError(
            f'got {len(serials)} serial numbers but the product has only '
            f'{len(units)} groups'
        )

    df = read_export(filepath)
    df, assignment = process_frame(df, units, serials)

    # Attach the parameter of this run so it can be stored with the rows
    df['EmployeeID'] = params.get('employee_id', '')

    return df, assignment

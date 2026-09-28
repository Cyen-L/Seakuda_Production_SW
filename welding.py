# welding.py
"""Turns one exported Excel file into the rows that get stored."""
import os
from datetime import datetime

import pandas as pd

# Column names of the exported Excel (order must match the file, 19 columns)
COLUMNS = [
    'Welding_Location', 'X_Coordinate', 'Y_Coordinate', 'Z_Coordinate', 'R_Coordinate',
    'Welding_Time', 'Model_Number', 'Data_Type', 'Standard_Number', 'Power_Code',
    'Peak_Current_KA', 'Average_Current_KA', 'Peak_Voltage_V', 'Average_Voltage_V',
    'Power_KW', 'Resistance_mO', 'Pressure_1_N', 'Pressure_2_N', 'Result',
]


def process_excel(filepath, params, units):
    """
    Read one Excel file and return the processed DataFrame.

    params: {'serials': [serial of group 1, serial of group 2, ...], 'employee_id'}
    """
    if not units or not any(units):
        raise ValueError('the current product has no usable layout, '
                         'check the "units" field of products/*.json')

    if len(params['serials']) != len(units):
        raise ValueError(
            f'got {len(params["serials"])} serial numbers but the product has '
            f'{len(units)} groups'
        )

    df = pd.read_excel(filepath)
    df = df.dropna(axis=1)

    if len(df.columns) != len(COLUMNS):
        raise ValueError(
            f'column count mismatch: the file has {len(df.columns)} columns, '
            f'{len(COLUMNS)} expected. Actual columns = {list(df.columns)}'
        )
    df.columns = COLUMNS

    # ---------- welding position matching ----------
    # Group k of "units" belongs to the k-th serial number
    serials = params['serials']

    df['Welding_Number'] = None
    for group_idx, group in enumerate(units, start=1):          # 1..N groups
        for unit_idx, ((y_min, y_max), (z_min, z_max)) in enumerate(group, start=1):
            mask = (
                (df['Y_Coordinate'] >= y_min) & (df['Y_Coordinate'] <= y_max) &
                (df['Z_Coordinate'] >= z_min) & (df['Z_Coordinate'] <= z_max)
            )
            df.loc[mask, 'Welding_Number'] = f"{group_idx}-{unit_idx}"

    for group_idx, serial in enumerate(serials, start=1):
        mask = df['Welding_Number'].str.startswith(f'{group_idx}-', na=False)
        df.loc[mask, 'Model_Number'] = serial

    # Drop the "<group>-" prefix, keep only the position number inside the group
    df['Welding_Number'] = df['Welding_Number'].str.split('-').str[-1]
    df['Welding_Number'] = df['Welding_Number'].str.zfill(2) + df['Welding_Location'].astype(str).str[0]
    # dropna=False matters: otherwise rows whose group key is empty are dropped from
    # the groupby, cumcount returns NaN, the whole column turns into float and
    # astype(str) yields numbers such as "01L1.0"
    seq = df.groupby(['Model_Number', 'Welding_Number'], dropna=False).cumcount() + 1
    df['Welding_Number'] = df['Welding_Number'].astype(str) + seq.astype(str)
    # ---------------------------------------------

    # Attach the parameters of this run so they can be stored together
    df['EmployeeID'] = params.get('employee_id', '')
    df['Timestamp'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    df['Source_File'] = os.path.basename(filepath)

    return df

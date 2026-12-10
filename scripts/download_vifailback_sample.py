from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from huggingface_hub import hf_hub_download

REPO_ID = "sii-rhos-ai/ViFailback-Dataset"

SAMPLE_52_FILES: list[str] = [
    "raw_data/cut_sausage/episode_0.hdf5",
    "raw_data/cut_sausage/episode_1.hdf5",
    "raw_data/grab_socket_unplug_charger_ep1/episode_128.hdf5",
    "raw_data/grab_socket_unplug_charger_ep1/episode_148.hdf5",
    "raw_data/grab_socket_unplug_charger_ep1/episode_6.hdf5",
    "raw_data/lift_lid_and_place_cube_ep1/episode_146.hdf5",
    "raw_data/pick_marker_draw_cross_ep1/episode_29.hdf5",
    "raw_data/pick_marker_draw_cross_ep1/episode_93.hdf5",
    "raw_data/pick_marker_draw_cross_ep2/episode_11.hdf5",
    "raw_data/pick_marker_draw_cross_ep2/episode_9.hdf5",
    "raw_data/pick_mouse_place_laptop/episode_12.hdf5",
    "raw_data/pick_mouse_place_laptop/episode_14.hdf5",
    "raw_data/pick_object_place_left_box_ep1/episode_2.hdf5",
    "raw_data/pick_object_place_left_box_ep1/episode_89.hdf5",
    "raw_data/pick_object_place_left_box_ep2/episode_31.hdf5",
    "raw_data/pick_orange_block_place_into_microwave/episode_174.hdf5",
    "raw_data/pick_pen_transfer_plate/episode_12.hdf5",
    "raw_data/pick_pen_transfer_plate/episode_4.hdf5",
    "raw_data/pick_pepsi_transfer_place_plate_ep1/episode_122.hdf5",
    "raw_data/pick_pepsi_transfer_place_plate_ep1/episode_6.hdf5",
    "raw_data/pick_pepsi_transfer_place_plate_ep1/episode_74.hdf5",
    "raw_data/pick_place_chem_ep1/episode_185.hdf5",
    "raw_data/pick_place_chem_ep2/episode_199.hdf5",
    "raw_data/pick_place_chem_ep2/episode_205.hdf5",
    "raw_data/pick_plate_from_drawer_put_pink_cube_ep1/episode_119.hdf5",
    "raw_data/pick_plate_from_drawer_put_pink_cube_ep1/episode_75.hdf5",
    "raw_data/pick_tape_thread_marker/episode_10.hdf5",
    "raw_data/place_block_into_drawer/episode_14.hdf5",
    "raw_data/place_spoon_drawer_push/episode_11.hdf5",
    "raw_data/place_spoon_drawer_push/episode_5.hdf5",
    "raw_data/pour_water_transparent_cup_ep1/episode_10.hdf5",
    "raw_data/pour_water_transparent_cup_ep1/episode_146.hdf5",
    "raw_data/pour_water_transparent_cup_ep1/episode_151.hdf5",
    "raw_data/pour_water_transparent_cup_ep2/episode_25.hdf5",
    "raw_data/pour_water_transparent_cup_ep2/episode_6.hdf5",
    "raw_data/pull_bottom_drawer_put_can_ep1/episode_29.hdf5",
    "raw_data/pull_bottom_drawer_put_can_ep1/episode_46.hdf5",
    "raw_data/pull_bottom_drawer_put_can_ep2/episode_15.hdf5",
    "raw_data/pull_open_drawer/episode_21.hdf5",
    "raw_data/pull_open_drawer/episode_24.hdf5",
    "raw_data/pull_top_drawer_put_controller/episode_2.hdf5",
    "raw_data/put_doll_pink_plate_stapler_purple_plate_ep1/episode_102.hdf5",
    "raw_data/put_mouse_basket_from_tray_ep1/episode_100.hdf5",
    "raw_data/put_mouse_basket_from_tray_ep1/episode_22.hdf5",
    "raw_data/put_mouse_basket_from_tray_ep1/episode_33.hdf5",
    "raw_data/put_mouse_basket_from_tray_ep1/episode_9.hdf5",
    "raw_data/stack_cup_cola/episode_1.hdf5",
    "raw_data/stack_cup_cola/episode_187.hdf5",
    "raw_data/stack_three_color_cubes_ep1/episode_11.hdf5",
    "raw_data/stack_three_color_cubes_ep1/episode_8.hdf5",
    "raw_data/stack_three_color_cubes_ep2/episode_39.hdf5",
    "raw_data/stack_three_color_cubes_ep2/episode_4.hdf5",
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=Path, default=Path("data/vifailback"))
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    targets = SAMPLE_52_FILES[: args.limit] if args.limit > 0 else SAMPLE_52_FILES
    args.out_dir.mkdir(parents=True, exist_ok=True)

    for idx, remote_path in enumerate(targets, start=1):
        _, task_name, filename = remote_path.split("/")
        dest = args.out_dir / task_name / filename
        if dest.exists():
            print(f"[{idx}/{len(targets)}] skip (exists): {dest}")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        cached = hf_hub_download(
            repo_id=REPO_ID,
            repo_type="dataset",
            filename=remote_path,
        )
        shutil.copy2(cached, dest)
        print(f"[{idx}/{len(targets)}] saved: {dest}")


if __name__ == "__main__":
    main()

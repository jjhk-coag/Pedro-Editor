"""Dictionary-based EN/PL translation catalog for the Pedro-Editor desktop UI."""

from __future__ import annotations

DEFAULT_LANGUAGE = "pl"

TRANSLATIONS: dict[str, dict[str, str]] = {
    "en": {
        # App header & common
        "app_title": "Pedro-Editor v0.3.0-m6.8",
        "header_subtitle": "Offline PDF toolkit — non-destructive processing",
        "language_label": "Language:",
        "theme_label": "Theme:",
        "theme_system": "System",
        "theme_light": "Light",
        "theme_dark": "Dark",
        "shortcuts_btn": "Shortcuts (F1)",
        "shortcuts_dialog_title": "Keyboard Shortcuts",
        "shortcuts_col_key": "Shortcut",
        "shortcuts_col_action": "Action",
        "sc_open": "Open PDF file",
        "sc_save": "Save annotated copy as...",
        "sc_help": "Show keyboard shortcuts",
        "sc_undo_redo": "Undo / Redo",
        "sc_copy_paste": "Copy / Paste overlays or clipboard",
        "sc_duplicate": "Duplicate selected overlays",
        "sc_group": "Group / Ungroup selected overlays",
        "sc_lock": "Lock / Unlock selected overlays",
        "sc_delete": "Delete selected overlays",
        "sc_escape": "Cancel active drag, rotation, or drawing",
        "sc_zoom": "Smooth zoom anchored at cursor",
        "sc_fit": "Fit page / Fit width",
        "sc_grid_snap": "Snap movement to object or page grid",
        "sc_edge_snap": "Magnetic edge snap to other objects",
        "sc_rot_snap": "Snap rotation to 10° relative steps",
        "sc_rot_snap_global": "Snap rotation to global 10° angles",
        "sc_mode_nav": "Select / Pan tool",
        "sc_mode_measure": "Distance / Polyline / Area tool",
        "sc_mode_annotate": "Stamp / Text / Highlight / Redact tool",
        "viewer_recent_files": "Recent",
        "viewer_recent_empty": "(No recent files)",
        "viewer_recent_clear": "Clear recent files",
        "viewer_recent_missing": "File not found: {path}",
        "viewer_send_to": "Send to...",
        "viewer_send_compress": "Compress PDF",
        "viewer_send_convert": "Convert PDF → Images",
        "viewer_send_pages": "Pages (Extract / Delete / Blank)",
        "viewer_send_split": "Split PDF",
        "viewer_send_rotate": "Rotate Pages",
        "viewer_send_reorder": "Reorder Pages",
        "viewer_send_flatten": "Flatten PDF",
        "viewer_send_watermark": "Watermark & Page Numbers",
        "lang_pl": "Polski (PL)",
        "lang_en": "English (EN)",
        "browse_file": "Browse...",
        "browse_dir": "Choose Folder...",
        "browse_files": "Add Files...",
        "clear_list": "Clear",
        "input_pdf": "Input PDF:",
        "output_pdf": "Output PDF:",
        "output_dir": "Output Folder:",
        "password": "Password (optional):",
        "password_placeholder": "Leave empty if not encrypted",
        "allow_overwrite": "Allow overwriting existing output file (never overwrites input)",
        "page_range": "Page range (optional):",
        "page_range_placeholder": "e.g. 1,3,5-7 (empty = all)",
        "page_range_required_placeholder": "e.g. 1,3,5-7",
        "dpi": "DPI:",
        "jpeg_quality": "JPEG quality:",
        "ready": "Ready.",
        "running": "Processing in background...",
        "status_group": "Status / Output Report",
        "open_output_folder": "Open Output Folder",
        "report_show": "Report ▲",
        "report_hide": "Hide Report ▼",
        "no_output_folder": "No output folder available yet.",
        "validation_error": "Input error",
        "error_title": "Error",
        "report_operation": "Operation",
        "report_status": "Status",
        "report_outputs": "Outputs",
        "report_warnings": "Warnings",
        "report_metrics": "Metrics",
        "report_compression_summary": "Size: {before} -> {after} ({saved}, {pct}%)",
        "report_failed": "Operation failed: {error}",
        "dialog_open_pdf": "Select PDF file",
        "dialog_open_pdfs": "Select PDF files",
        "dialog_save_pdf": "Save output PDF as",
        "dialog_open_images": "Select image files",
        "dialog_select_dir": "Select output folder",
        "filter_pdf": "PDF files (*.pdf);;All files (*.*)",
        "filter_images": (
            "Image files (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp);;All files (*.*)"
        ),
        "filter_stamp_images": (
            "Stamp images (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp *.svg);;All files (*.*)"
        ),
        "err_missing_input_pdf": "Please select an input PDF file.",
        "err_missing_output_pdf": "Please specify an output PDF path.",
        "err_missing_output_dir": "Please specify an output folder.",
        "err_missing_page_spec": "Please specify at least one page or range.",
        "err_missing_images": "Please add at least one image file.",
        "err_min_merge_pdfs": "Please add at least 2 PDF files to merge.",
        "err_invalid_order": "Page order must be comma-separated positive integers (e.g. 3,1,2).",
        "err_invalid_ranges": (
            "Please enter one or more semicolon-separated page ranges (e.g. 1-2;3-4)."
        ),
        # Tabs
        "tab_viewer": "Viewer & Editor",
        "tab_compress": "Compress",
        "tab_convert": "Convert",
        "tab_pages": "Pages",
        "tab_split_merge": "Split & Merge",
        "tab_rotate": "Rotate",
        "tab_reorder": "Reorder",
        "tab_flatten": "Flatten",
        "tab_watermark": "Watermark & Numbers",
        # Tab 1: Compress
        "compress_group": "PDF Compression",
        "compress_preset": "Preset:",
        "compress_preset_light": "Light (200 DPI, Q85)",
        "compress_preset_balanced": "Balanced (150 DPI, Q72)",
        "compress_preset_strong": "Strong (110 DPI, Q55)",
        "compress_preset_scan_grayscale": "Scan Grayscale (150 DPI, Q65)",
        "compress_override_dpi": "Override DPI",
        "compress_override_quality": "Override JPEG quality",
        "compress_grayscale": "Convert images to grayscale",
        "compress_strip_metadata": "Strip document metadata",
        "compress_run": "Compress PDF",
        "compress_tooltip": (
            "Downsample and recompress raster images while preserving transparency and annotations."
        ),
        # Tab 2: Convert
        "convert_pdf_to_img_group": "PDF → Images",
        "convert_img_format": "Output format:",
        "convert_prefix": "Filename prefix (optional):",
        "convert_prefix_placeholder": "Defaults to input PDF name",
        "convert_pdf_to_img_run": "Export Images",
        "convert_pdf_to_img_tooltip": "Render selected PDF pages to PNG, JPG, TIFF, or WebP.",
        "convert_img_to_pdf_group": "Images → PDF",
        "convert_input_images": "Input images:",
        "convert_page_size": "Page size:",
        "convert_page_size_auto": "Auto (fit image)",
        "convert_img_to_pdf_run": "Create PDF",
        "convert_img_to_pdf_tooltip": (
            "Assemble raster images (including multi-page TIFFs) into a single PDF."
        ),
        # Tab 3: Pages
        "pages_group": "Page Management",
        "pages_action": "Action:",
        "pages_action_extract": "Extract selected pages",
        "pages_action_delete": "Delete selected pages",
        "pages_action_remove_blank": "Remove blank pages",
        "pages_spec": "Pages (1-based):",
        "pages_blank_group": "Blank page detection settings",
        "pages_white_threshold": "White threshold (100-254):",
        "pages_max_ink_ratio": "Max ink ratio (0.0-0.5):",
        "pages_margin_ratio": "Margin crop ratio (0.0-0.24):",
        "pages_render_dpi": "Detection DPI:",
        "pages_run": "Run Page Operation",
        "pages_tooltip": "Extract, delete, or automatically remove blank scanned pages.",
        # Tab 4: Split & Merge
        "split_group": "Split PDF",
        "split_mode": "Split mode:",
        "split_mode_single_pages": "Single pages",
        "split_mode_every_n": "Every N pages",
        "split_mode_ranges": "Custom ranges",
        "split_chunk_size": "Pages per file (N):",
        "split_ranges": "Ranges (; separated):",
        "split_ranges_placeholder": "e.g. 1-2;3-5;6",
        "split_run": "Split PDF",
        "split_tooltip": "Split a PDF into multiple files in the output folder.",
        "merge_group": "Merge PDFs",
        "merge_input_pdfs": "Input PDFs (in order):",
        "merge_run": "Merge PDFs",
        "merge_tooltip": "Combine two or more PDF files in list order into a single PDF.",
        # Tab 5: Rotate
        "rotate_group": "Rotate Pages",
        "rotate_angle": "Rotation angle (clockwise):",
        "rotate_run": "Rotate PDF",
        "rotate_tooltip": "Rotate selected or all pages clockwise by 90°, 180°, or 270°.",
        # Tab 6: Reorder
        "reorder_group": "Reorder Pages",
        "reorder_order": "New page order (1-based):",
        "reorder_order_placeholder": "e.g. 3,1,2",
        "reorder_run": "Reorder PDF",
        "reorder_tooltip": "Reorder all pages according to an exact 1-based permutation.",
        # Tab 7: Flatten
        "flatten_group": "Flatten PDF",
        "flatten_mode": "Mode:",
        "flatten_mode_vector": "Vector (preserve sharpness)",
        "flatten_mode_raster": "Raster (render to images)",
        "flatten_annots": "Flatten annotations / comments",
        "flatten_widgets": "Flatten form fields (widgets)",
        "flatten_raster_dpi": "Raster DPI:",
        "flatten_run": "Flatten PDF",
        "flatten_tooltip": "Bake annotations, form fields, and layers into static page content.",
        # Tab 0: Viewer & Editor
        "viewer_open_pdf": "Open PDF...",
        "viewer_save_copy": "Save Copy As...",
        "viewer_flatten_on_save": "Flatten on save",
        "viewer_fit_width": "Fit Width",
        "viewer_fit_page": "Fit Page",
        "viewer_no_document": "No document open",
        "viewer_pages_title": "Pages",
        "viewer_thumb_rotate": "Rotate 90°",
        "viewer_thumb_up": "Move Up",
        "viewer_thumb_down": "Move Down",
        "viewer_thumb_delete": "Delete",
        "viewer_mode_select": "Select",
        "viewer_mode_pan": "Pan",
        "viewer_mode_calibrate": "Calibrate",
        "viewer_mode_distance": "Distance",
        "viewer_mode_polyline": "Polyline",
        "viewer_mode_area": "Area",
        "viewer_mode_stamp": "Stamp",
        "viewer_toggle_thumbs": "Pages",
        "viewer_toggle_props": "Properties",
        "viewer_close_panel": "Close panel",
        "viewer_float_panel": "Float / dock panel",
        "viewer_props_title": "Properties",
        "viewer_props_edit_stamp": "Editing Stamp",
        "viewer_props_edit_measurement": "Editing Measurement",
        "viewer_props_done_edit": "Done",
        "viewer_scale_group": "Scale & Measurement",
        "viewer_scale_preset": "Scale ratio:",
        "viewer_scale_active": "Active scale:",
        "viewer_scale_custom": "Custom",
        "viewer_scale_set_default": "Set as default scale for this file",
        "viewer_unit": "Unit:",
        "viewer_meas_group": "Measurement Properties",
        "ribbon_home": "Home",
        "ribbon_comment": "Comment",
        "ribbon_measure": "Measure",
        "ribbon_processing": "PDF Processing",
        "ribbon_use_open_pdf": "Use Open PDF",
        "viewer_mode_typewriter": "Typewriter",
        "viewer_mode_underline": "Underline",
        "viewer_mode_strikethrough": "Strikeout",
        "viewer_mode_line": "Line",
        "viewer_mode_pencil": "Pencil",
        "viewer_mode_pen": "Pen",
        "viewer_mode_fineliner": "Fineliner",
        "viewer_mode_brush": "Brush",
        "viewer_mode_crayon": "Crayon",
        "viewer_mode_watercolor": "Watercolor",
        "viewer_mode_marker": "Marker",
        "viewer_mode_spray": "Spray",
        "viewer_mode_eraser": "Eraser",
        "viewer_brush_color": "Color",
        "viewer_brush_size": "Size:",
        "viewer_brush_opacity": "Opacity:",
        "viewer_new_doc_tab": "Open another PDF in a new tab",
        "viewer_props_params": "Parameters",
        "proc_preview_title": "Document Preview",
        "proc_thumbs_title": "Select Pages",
        "proc_sel_all": "All",
        "proc_sel_none": "None",
        "proc_sel_invert": "Invert",
        "proc_sel_summary": "Selected: {spec}",
        "proc_drop_hint": "Drop a PDF file here or pick one from the tool panel",
        "viewer_mode_polyline_shape": "Polyline",
        "viewer_mode_polygon": "Polygon",
        "viewer_mode_cloud": "Cloud",
        "viewer_mode_angle": "Angle",
        "viewer_shapes_btn": "Shapes",
        "viewer_custom_shapes_btn": "Custom",
        "viewer_shape_by_dim": "By Dimensions...",
        "viewer_shape_save_custom": "Save selected as custom shape...",
        "viewer_shape_delete_custom": "Delete custom shape",
        "viewer_shape_prompt_title": "Save Custom Shape",
        "viewer_shape_prompt_label": "Shape name:",
        "viewer_shape_saved": "Saved custom shape: {name}",
        "viewer_shape_custom_empty": "(No saved custom shapes)",
        "shape_rect": "Rectangle",
        "shape_square": "Square",
        "shape_ellipse": "Ellipse",
        "shape_circle": "Circle",
        "shape_triangle": "Triangle (3)",
        "shape_pentagon": "Pentagon (5)",
        "shape_hexagon": "Hexagon (6)",
        "shape_octagon": "Octagon (8)",
        "shape_polygon": "Regular Polygon (N)",
        "shape_cloud": "Revision Cloud",
        "shape_dlg_title": "Create Shape by Dimensions",
        "shape_dlg_kind": "Shape:",
        "shape_dlg_sides": "Sides (N):",
        "shape_dlg_width": "Width:",
        "shape_dlg_height": "Height:",
        "shape_dlg_preview": "Size on page:",
        "viewer_annot_rotation": "Rotation:",
        "viewer_annot_width": "Width:",
        "viewer_annot_height": "Height:",
        "viewer_annot_save_custom": "Save as custom shape...",
        "viewer_copy": "Copy",
        "viewer_duplicate": "Duplicate",
        "viewer_grid_object": "Grid: Object",
        "viewer_grid_global": "Grid: Page",
        "viewer_grid_tooltip": (
            "Toggle Ctrl grid snapping between the object's rotated edge frame "
            "and the global page grid"
        ),
        "viewer_meas_label_override": "Label override:",
        "viewer_meas_label_placeholder": "Auto-calculated",
        "viewer_meas_line_width": "Line width:",
        "viewer_meas_ref_length": "Reference real length:",
        "viewer_meas_apply_scale": "Apply scale from reference",
        "viewer_calibrate_dialog_title": "Calibrate Scale",
        "viewer_calibrate_dialog_prompt": "Enter real-world length of the picked segment ({unit}):",
        "viewer_stamp_group": "Stamp Builder",
        "viewer_stamp_kind": "Kind:",
        "viewer_stamp_kind_preset": "Preset",
        "viewer_stamp_kind_text": "Custom text",
        "viewer_stamp_kind_image": "Image / SVG",
        "viewer_stamp_preset": "Preset:",
        "viewer_stamp_text": "Text:",
        "viewer_stamp_text_placeholder": "Enter stamp text...",
        "viewer_stamp_image": "Image:",
        "viewer_stamp_include_date": "Include date",
        "viewer_stamp_signer": "Signer:",
        "viewer_stamp_signer_placeholder": "Optional name / license",
        "viewer_stamp_size": "Size (W×H):",
        "viewer_stamp_rotation": "Rotation:",
        "viewer_stamp_opacity": "Opacity:",
        "viewer_stamp_as_annot": "Save as editable PDF annotation",
        "viewer_stamp_from_selection": "From selection...",
        "viewer_stamp_from_file": "From file...",
        "viewer_stamp_save_ctx": "Save as stamp...",
        "viewer_stamp_custom_section": "Custom stamps",
        "viewer_stamp_custom_empty": "(No custom stamps)",
        "viewer_stamp_delete_custom": "Delete custom stamp",
        "viewer_stamp_manage": "Manage stamps...",
        "viewer_stamp_mgr_title": "Stamp Manager & Builder",
        "viewer_stamp_mgr_use": "Use stamp",
        "viewer_stamp_mgr_rename": "Rename",
        "viewer_stamp_mgr_save": "Save to My Stamps",
        "viewer_stamp_mgr_place": "Insert on page",
        "viewer_stamp_mgr_tab_text": "Text stamp",
        "viewer_stamp_mgr_tab_file": "Image / SVG",
        "viewer_stamp_mgr_name": "Name:",
        "viewer_stamp_mgr_subtitle": "Subtitle:",
        "viewer_stamp_mgr_preview": "Preview",
        "viewer_stamp_color": "Stamp color:",
        "viewer_stamp_recolor": "Recolor stamp:",
        "viewer_stamp_replace_color": "Replace color:",
        "viewer_stamp_replace_from": "From:",
        "viewer_stamp_replace_to": "To:",
        "viewer_stamp_replace_tol": "Tolerance:",
        "viewer_annot_line_color": "Line color:",
        "viewer_kind_line": "Line",
        "viewer_kind_arrow": "Arrow",
        "viewer_kind_polyline": "Polyline",
        "viewer_kind_rect": "Rectangle",
        "viewer_kind_ellipse": "Ellipse",
        "viewer_kind_polygon": "Polygon",
        "viewer_kind_cloud": "Cloud",
        "viewer_kind_text": "Text",
        "viewer_kind_typewriter": "Typewriter",
        "viewer_kind_callout": "Callout",
        "viewer_kind_highlight": "Highlight",
        "viewer_kind_underline": "Underline",
        "viewer_kind_strikethrough": "Strikethrough",
        "viewer_kind_pencil": "Freehand",
        "viewer_kind_note": "Note",
        "viewer_kind_distance": "Distance",
        "viewer_kind_area": "Area",
        "viewer_kind_angle": "Angle",
        "viewer_stamp_prompt_title": "New Custom Stamp",
        "viewer_stamp_prompt_label": "Stamp name:",
        "viewer_stamp_preset_section": "Built-in presets",
        "viewer_overlays_group": "Overlays (Measurements & Stamps)",
        "viewer_delete_overlay": "Delete Selected",
        "viewer_clear_overlays": "Clear All",
        "viewer_err_empty_stamp_text": "Please enter custom stamp text before placing.",
        "viewer_err_missing_stamp_image": "Please select a stamp image file before placing.",
        "viewer_undo": "Undo",
        "viewer_redo": "Redo",
        "viewer_paste": "Paste",
        "viewer_mode_text": "Text",
        "viewer_mode_callout": "Callout",
        "viewer_mode_arrow": "Arrow",
        "viewer_mode_highlight": "Highlight",
        "viewer_mode_note": "Note",
        "viewer_mode_redact": "Redact",
        "viewer_bookmarks_title": "Bookmarks",
        "viewer_bookmark_add": "Add",
        "viewer_bookmark_delete": "Delete",
        "viewer_bookmark_prompt_title": "New Bookmark",
        "viewer_bookmark_prompt_label": "Bookmark title:",
        "viewer_meas_new_independent": "Detach new measurement from file default scale",
        "viewer_meas_independent": "Independent scale (keep fixed on file scale change)",
        "viewer_annot_group": "Annotation Properties",
        "viewer_annot_text": "Text:",
        "viewer_annot_font_size": "Font size:",
        "viewer_annot_opacity": "Opacity:",
        "viewer_redact_group": "Redaction Properties",
        "viewer_redact_overlay": "Overlay text:",
        "viewer_group_btn": "Group",
        "viewer_ungroup_btn": "Ungroup",
        "viewer_lock_btn": "Lock / Unlock",
        "viewer_z_front": "Front",
        "viewer_z_forward": "Up",
        "viewer_z_backward": "Down",
        "viewer_z_back": "Back",
        "watermark_group": "Watermark (Text / Image)",
        "watermark_text": "Text:",
        "watermark_text_placeholder": "e.g. CONFIDENTIAL / DRAFT",
        "watermark_image": "Image (optional):",
        "watermark_opacity": "Opacity (%):",
        "watermark_rotation": "Rotation (°):",
        "watermark_font_size": "Font size:",
        "watermark_tiled": "Tile across entire page",
        "watermark_run": "Apply Watermark",
        "watermark_tooltip": "Add a rotated semi-transparent text or image watermark.",
        "numbers_group": "Page Numbering",
        "numbers_template": "Template:",
        "numbers_position": "Position:",
        "numbers_pos_bottom_center": "Bottom center",
        "numbers_pos_bottom_right": "Bottom right",
        "numbers_pos_bottom_left": "Bottom left",
        "numbers_pos_top_center": "Top center",
        "numbers_pos_top_right": "Top right",
        "numbers_pos_top_left": "Top left",
        "numbers_start": "Start number:",
        "numbers_run": "Add Page Numbers",
        "numbers_tooltip": "Stamp formatted headers or footers onto selected pages.",
        "err_missing_watermark": "Please enter watermark text or choose an image file.",
        "viewer_reset_layout": "Reset Layout",
        "viewer_ctx_properties": "Properties...",
        "viewer_ctx_layer": "Layer",
        "viewer_ctx_lock": "Lock",
        "viewer_ctx_unlock": "Unlock",
        "viewer_meas_cat_scale": "Scale",
        "viewer_meas_cat_length": "Length",
        "viewer_meas_cat_visual": "Visual Effects",
        "viewer_meas_exact_length": "Exact length:",
        "viewer_meas_apply_length": "Set length",
        "viewer_meas_line_style": "Line style:",
        "viewer_line_solid": "Solid",
        "viewer_line_dashed": "Dashed",
        "viewer_line_dotted": "Dotted",
        "viewer_line_wavy": "Wavy",
        "viewer_line_double": "Double",
        "viewer_meas_line_color": "Line color:",
        "viewer_meas_line_opacity": "Line opacity:",
        "viewer_meas_comment": "Comment:",
        "viewer_choose_color": "Color...",
        "viewer_annot_font_family": "Font:",
        "viewer_annot_style": "Style:",
        "viewer_annot_align": "Alignment:",
        "viewer_align_left": "Left",
        "viewer_align_center": "Center",
        "viewer_align_right": "Right",
        "viewer_align_justify": "Justify",
        "viewer_annot_text_color": "Text color:",
        "viewer_annot_bg_color": "Background color:",
        "viewer_annot_bg_opacity": "Background opacity:",
        "viewer_annot_line_width": "Line width:",
        "viewer_redact_fill_color": "Fill color:",
        "ribbon_view": "View",
        "ribbon_file": "File",
        "grp_tools": "Tools",
        "grp_view": "View",
        "grp_content_beta": "Content (Beta)",
        "grp_comments": "Comments",
        "grp_zoom": "Zoom",
        "grp_page": "Page",
        "grp_panels": "Panels",
        "grp_grid_appearance": "Grid & View",
        "grp_text_notes": "Text & Notes",
        "grp_markup": "Markup",
        "grp_lines_shapes": "Lines & Shapes",
        "grp_drawing": "Drawing",
        "grp_stamps_redact": "Stamps & Redact",
        "grp_objects": "Objects",
        "grp_measurements": "Measurements",
        "grp_scale_units": "Scale & Units",
        "grp_shapes": "Shapes",
        "view_zoom_in": "Zoom In",
        "view_zoom_out": "Zoom Out",
        "view_zoom_100": "100%",
        "view_rotate_left": "Rotate L",
        "view_rotate_right": "Rotate R",
        "view_status_bar": "Status Bar",
        "view_fullscreen": "Full Screen",
        "viewer_flatten_item": "Flatten Element",
        "viewer_flatten_item_tip": "Bake only the selected element permanently into the page",
        "native_edit_text": "Detect Text",
        "native_edit_text_tip": (
            "Drag a rectangle on the page to detect PDF text and copy it as editable text"
        ),
        "native_edit_objects": "Detect Objects",
        "native_edit_objects_tip": (
            "Drag a rectangle on the page to detect PDF vectors, images, and annotations"
        ),
        "native_edit_group": "Detected PDF Objects",
        "native_field_count": "Detected:",
        "native_field_kind": "Type:",
        "native_field_text": "Text:",
        "native_field_font": "Font size:",
        "native_apply_btn": "Copy to Clipboard",
        "native_delete_btn": "Copy selected as editable object",
        "native_convert_all_btn": "Copy detected as editable objects",
        "native_convert_selected_btn": "Copy selected as editable object",
        "native_restore_btn": "Clear detected",
        "native_clear_detected_btn": "Clear detected",
        "native_area_text_hint": "Drag a rectangle to detect text in that area (Esc to cancel)",
        "native_area_objects_hint": (
            "Drag a rectangle to detect objects in that area (Esc to cancel)"
        ),
        "native_area_empty_hud": "No objects found in selected area",
        "native_area_found_hud": "Detected: {count}",
        "native_copied_hud": "Copied to clipboard",
        "native_cloned_hud": "Copied as editable object",
        "native_cloned_many_hud": "Copied {count} editable objects",
        "bs_print": "Print",
        "print_title": "Print PDF",
        "print_printer": "Printer:",
        "print_copies": "Copies:",
        "print_collate": "Collate",
        "print_pages_group": "Page Range",
        "print_pages_all": "All pages",
        "print_pages_current": "Current page",
        "print_pages_range": "Custom range:",
        "print_orientation": "Orientation:",
        "print_orient_auto": "Auto",
        "print_orient_portrait": "Portrait",
        "print_orient_landscape": "Landscape",
        "print_scaling": "Scaling:",
        "print_scale_fit": "Fit to page",
        "print_scale_actual": "Actual size (100%)",
        "print_scale_shrink": "Shrink oversized pages",
        "print_color_mode": "Color:",
        "print_color": "Color",
        "print_grayscale": "Grayscale",
        "print_preview_title": "Print Preview",
        "print_run_btn": "Print",
        "print_sys_dialog_btn": "System Dialog...",
        "print_no_printers": "No printers found. Connect a printer or use PDF print.",
        "print_success": "Sent {pages} page(s) to printer.",
        "print_failed": "Printing failed: {error}",
        "proc_tip_compress": (
            "Reduce PDF file size using DPI downsampling, quality slider, "
            "live size estimate, or automatic max-size target."
        ),
        "proc_tip_convert": (
            "Export PDF pages to PNG/JPG/TIFF/WebP images or assemble images "
            "(including multi-page TIFFs) into a new PDF."
        ),
        "proc_tip_pages": (
            "Extract selected pages, delete unwanted pages, or automatically "
            "detect and remove blank scanned sheets."
        ),
        "proc_tip_split_merge": (
            "Split a PDF into single pages, chunks, or custom ranges, "
            "or merge multiple PDF documents into one file."
        ),
        "proc_tip_rotate": (
            "Permanently rotate all or selected pages by 90°, 180°, or 270° "
            "into a new non-destructive PDF copy."
        ),
        "proc_tip_reorder": (
            "Rearrange document pages into any custom sequence "
            "(e.g. 3,1,2) without modifying the original file."
        ),
        "proc_tip_flatten": (
            "Permanently bake annotations, forms, stamps, and layers into static "
            "vector or raster page content."
        ),
        "proc_tip_watermark": (
            "Add semi-transparent text/image watermarks and formatted page numbers "
            "in headers or footers."
        ),
        "proc_tip_open": "Open a separate PDF file for batch processing.",
        "proc_tip_new_blank": "Create a brand-new blank PDF document and load it here.",
        "proc_tip_use_open": "Load the PDF currently open in the editor into this tool.",
        "proc_tip_back": "Return to the interactive PDF editor.",
        "viewer_delete_short": "Delete",
        "props_empty_hint": "No element is selected to display properties.",
        "objects_dock_title": "Objects List",
        "objects_dock_tip": "List of all elements, comments, and stamps in the active document",
        "objects_search_placeholder": "Filter objects...",
        "objects_filter_all": "All",
        "objects_filter_meas": "Measurements",
        "objects_filter_annot": "Comments",
        "objects_filter_stamp": "Stamps",
        "objects_filter_redact": "Redactions",
        "objects_filter_flat": "Flattened",
        "colors_recent": "Recent colors",
        "colors_quick": "Quick colors",
        "colors_more": "More colors...",
        "dual_color_slot1": "Color 1 (click to activate or change)",
        "dual_color_slot2": "Color 2 (click to activate or change)",
        "viewer_annot_underline_color": "Underline color",
        "disabled_reason_prefix": "Unavailable",
        "reason_no_selection": "select an element first",
        "reason_need_two_items": "select at least 2 elements to group",
        "reason_not_grouped": "selected element is not part of a group",
        "reason_locked": "unlock the element first",
        "bs_back": "Back",
        "bs_open": "Open",
        "bs_save_copy": "Save Copy",
        "bs_save_as": "Save As...",
        "bs_process_current": "Process PDF & Save As...",
        "bs_process_standalone": "PDF Processing",
        "bs_new_doc": "New Document",
        "bs_new_doc_default_name": "New_Document",
        "bs_new_doc_group": "Create Blank PDF",
        "bs_new_blank_quick": "New Blank PDF",
        "bs_processing": "PDF Processing",
        "bs_processing_desc": (
            "Run batch operations on the active document or open/create a separate PDF."
        ),
        "bs_doc_props": "Document Properties",
        "bs_doc_props_group": "Active Document Summary",
        "bs_close_doc": "Close",
        "bs_close_all": "Close All",
        "bs_preferences": "Preferences",
        "bs_preferences_group": "Application Settings",
        "bs_browse": "Browse...",
        "bs_recent_files": "Recent Files",
        "bs_recent_search": "Search recent files...",
        "bs_page_format": "Page format:",
        "bs_orientation": "Orientation:",
        "bs_portrait": "Portrait",
        "bs_landscape": "Landscape",
        "bs_page_count": "Pages:",
        "bs_create_open": "Create & Open",
        "bs_prop_file": "File:",
        "bs_prop_path": "Path:",
        "bs_prop_size": "Size:",
        "bs_prop_pages": "Pages:",
        "bs_prop_page_size": "Page size:",
        "bs_prop_scale": "Scale:",
        "bs_prop_title": "Title:",
        "bs_prop_author": "Author:",
        "bs_prop_overlays": "Meas. / Annots / Stamps / Flat:",
        "bs_pref_theme": "Theme:",
        "bs_pref_lang": "Language:",
        "bs_pref_grid": "Snap grid:",
        "grid_mode_object": "Object-aligned grid",
        "grid_mode_global": "Global page grid",
        "bs_exp_native_enable": "Enable PDF object detection & copy (Beta)",
        "bs_exp_native_note": (
            "Detects pre-existing text, annotations, images, and vectors per page "
            "so you can copy them to clipboard or clone as editable overlays."
        ),
        "proc_back_to_editor": "Editor",
        "proc_open_file_btn": "Open PDF...",
        "proc_new_blank_btn": "New Blank PDF",
        "compress_quality_pct": "Quality (%):",
        "compress_estimate_prefix": "Estimated output:",
        "compress_estimate_no_file": "Select an input PDF to preview estimated compressed size.",
        "compress_estimate_text_only": "Text-only PDF — minimal image savings expected.",
        "compress_estimate_err": "Could not estimate size for this file.",
        "compress_max_size_enable": "Limit maximum output size:",
        "compress_max_size_label": "Max size:",
        "compress_target_hint": (
            "Automatically searches for the highest quality fitting below this limit."
        ),
        # M17: Rich comment/label styling, end caps, live length, copy/paste style
        "viewer_label_style_group": "Comment & Label Style",
        "viewer_label_box_style_group": "Frame & Shape",
        "viewer_label_caption": "Caption:",
        "viewer_label_caption_placeholder": "Optional comment on line...",
        "viewer_label_shape": "Shape:",
        "viewer_label_shape_rect": "Rectangle",
        "viewer_label_shape_rounded": "Rounded",
        "viewer_label_shape_pill": "Pill",
        "viewer_label_shape_hexagon": "Hexagon",
        "viewer_label_shape_bubble": "Bubble",
        "viewer_label_shape_underline_only": "Underline",
        "viewer_label_shape_none": "None (text)",
        "viewer_label_opacity": "Label opacity:",
        "viewer_label_bg_toggle": "Background",
        "viewer_label_no_bg": "No fill",
        "viewer_label_bg_opacity": "Bg opacity:",
        "viewer_label_border_style": "Border:",
        "viewer_border_none": "None",
        "viewer_border_solid": "Solid",
        "viewer_border_dashed": "Dashed",
        "viewer_border_dotted": "Dotted",
        "viewer_border_double": "Double",
        "viewer_label_border_width": "Border width:",
        "viewer_label_border_color": "Border color:",
        "viewer_label_text_color": "Text color:",
        "viewer_label_color_auto": "Auto (line)",
        "viewer_label_reset_color_tip": "Reset to line color",
        "viewer_label_font": "Font:",
        "viewer_label_bold_tip": "Bold",
        "viewer_label_italic_tip": "Italic",
        "viewer_label_align_with_line": "Align along line",
        "viewer_label_show_leader": "Leader line",
        "viewer_label_show_value": "Show measured value",
        "viewer_label_reset_pos": "Reset position",
        "viewer_label_reset_pos_tip": "Reset label offset back to anchor (0, 0)",
        "viewer_meas_end_cap": "End caps:",
        "viewer_annot_start_cap": "Start cap:",
        "viewer_annot_end_cap": "End cap:",
        "viewer_cap_none": "None",
        "viewer_cap_butt": "Butt bar (|)",
        "viewer_cap_closed_arrow": "Closed arrow",
        "viewer_cap_open_arrow": "Open arrow",
        "viewer_cap_tick": "Arch. tick (/)",
        "viewer_cap_dot": "Dot (●)",
        "viewer_cap_diamond": "Diamond (◆)",
        "viewer_annot_length": "Length:",
        "viewer_copy_style": "Copy Style",
        "viewer_paste_style": "Paste Style",
        "viewer_style_copied_hud": "Style copied",
        "viewer_style_pasted_hud": "Style applied ({count})",
        "reason_no_style_source": "select a measurement or annotation to copy style from",
        "reason_no_copied_style": "copy a style first (Ctrl+Shift+C)",
        "reason_no_style_target": "select at least one measurement or annotation",
        # M18: UI polish, label rotation, extended tooltips, disabled reasons, unsaved dialog
        "viewer_label_rotation": "Label rotation:",
        "viewer_label_reset_rot_tip": "Reset label rotation to 0°",
        "colors_recent_short": "Recent colors",
        "reason_no_document": "open a PDF document first",
        "reason_empty_clipboard": "clipboard is empty",
        "reason_nothing_to_undo": "nothing to undo",
        "reason_nothing_to_redo": "nothing to redo",
        "reason_cannot_flatten": "select a measurement, stamp, or comment to flatten",
        "reason_first_page": "already on the first page",
        "reason_last_page": "already on the last page",
        "unsaved_title": "Unsaved Changes",
        "unsaved_single_msg": "Document \"{name}\" has unsaved changes. Save before closing?",
        "unsaved_multi_msg": (
            "The following documents have unsaved changes:\n{names}\n\n"
            "Save changes before closing?"
        ),
        "unsaved_btn_save": "Save",
        "unsaved_btn_discard": "Close Without Saving",
        "unsaved_btn_cancel": "Cancel",
        "ext_tip_file": (
            "Open the File Backstage menu to open, create, save, print, "
            "inspect properties, or batch-process PDFs."
        ),
        "ext_tip_open": (
            "Open an existing PDF document in a new editor tab without modifying the original file."
        ),
        "ext_tip_save": (
            "Export a non-destructive copy of the current document including "
            "all comments, measurements, and stamps."
        ),
        "ext_tip_print": (
            "Open the Print dialog with live page preview, scaling, orientation, "
            "and grayscale options."
        ),
        "ext_tip_undo": "Revert the last editing operation on the active document tab.",
        "ext_tip_redo": "Reapply the last undone editing operation on the active document tab.",
        "ext_tip_theme": (
            "Switch application appearance between System, Light, and Dark themes."
        ),
        "ext_tip_lang": (
            "Switch the interface language immediately between Polish and English."
        ),
        "ext_tip_shortcuts": (
            "View the complete reference table of keyboard shortcuts and snapping modifiers."
        ),
        "ext_tip_select": (
            "Select, move, resize, rotate, or right-click overlays; "
            "drag a marquee to select multiple elements."
        ),
        "ext_tip_pan": (
            "Drag the page smoothly in any direction. "
            "Also available anytime by holding the middle mouse button."
        ),
        "ext_tip_copy": (
            "Copy the selected overlays so they can be pasted onto the same or another page."
        ),
        "ext_tip_paste": (
            "Paste copied overlays or insert an image or text from the system clipboard."
        ),
        "ext_tip_duplicate": (
            "Create an immediate offset duplicate of every selected overlay in one step."
        ),
        "ext_tip_delete": (
            "Delete all selected unlocked overlays (undoable with Ctrl+Z)."
        ),
        "ext_tip_zoom_in": (
            "Zoom in toward the page center. "
            "Use Ctrl+Mouse Wheel to zoom smoothly under the cursor."
        ),
        "ext_tip_zoom_out": (
            "Zoom out from the current view. Use Ctrl+Mouse Wheel for smooth cursor-anchored zoom."
        ),
        "ext_tip_zoom_combo": (
            "Choose a preset zoom level or type any percentage from 5% to 6400% and press Enter."
        ),
        "ext_tip_zoom_100": "Reset zoom to actual 100% (1:1 screen scale).",
        "ext_tip_fit_width": (
            "Scale the current page so its full width fits cleanly inside the viewport."
        ),
        "ext_tip_fit_page": (
            "Scale the current page so the entire sheet is visible inside the viewport."
        ),
        "ext_tip_rotate_left": (
            "Rotate the current page 90° counter-clockwise in memory (undoable, non-destructive)."
        ),
        "ext_tip_rotate_right": (
            "Rotate the current page 90° clockwise in memory (undoable, non-destructive)."
        ),
        "ext_tip_thumbs": "Show or hide the dockable Pages & Bookmarks sidebar.",
        "ext_tip_props": (
            "Show or hide the Properties dock to inspect and style the selected object."
        ),
        "ext_tip_objects": (
            "Open the searchable list of all measurements, comments, stamps, "
            "and redactions in the active tab."
        ),
        "ext_tip_bookmarks": (
            "Open the Bookmarks panel to jump to sections or add new PDF bookmarks."
        ),
        "ext_tip_statusbar": (
            "Show or hide the bottom document status bar with coordinates, "
            "page jumper, and zoom slider."
        ),
        "ext_tip_reset_layout": (
            "Restore all dockable panels back to their default docked positions."
        ),
        "ext_tip_grid": (
            "Toggle Ctrl-snap grid between the selected object's local frame "
            "and the global page grid."
        ),
        "ext_tip_fullscreen": (
            "Expand the workspace to full screen (press F11 again to exit)."
        ),
        "ext_tip_native_text": (
            "Drag a rectangle over PDF text to detect it, copy to clipboard, "
            "or convert to an editable overlay."
        ),
        "ext_tip_native_objects": (
            "Drag a rectangle over PDF vectors, images, or annotations to detect "
            "and clone them as editable overlays."
        ),
        "ext_tip_text": (
            "Click or drag to place a framed text box with rich formatting, "
            "background, and custom border shapes."
        ),
        "ext_tip_typewriter": (
            "Place transparent borderless text directly on top of the PDF page."
        ),
        "ext_tip_callout": (
            "Place a text box linked with a pointer leader arrow "
            "aimed at a specific drawing detail."
        ),
        "ext_tip_note": (
            "Drop a compact sticky note icon onto the page to hold review comments."
        ),
        "ext_tip_highlight": (
            "Drag across text or drawings to apply a translucent highlighter stroke "
            "(auto-snaps to PDF text)."
        ),
        "ext_tip_underline": "Draw an underline beneath text or important notes on the page.",
        "ext_tip_strikethrough": "Draw a strikeout line across superseded text or drawing items.",
        "ext_tip_line": (
            "Draw a straight vector line with customizable end caps, live calibrated length, "
            "and optional rotated caption."
        ),
        "ext_tip_arrow": (
            "Draw a directional arrow with customizable start/end caps and optional caption."
        ),
        "ext_tip_polyline_shape": (
            "Click vertices to draw a multi-segment open polyline; "
            "double-click or press Enter to finish."
        ),
        "ext_tip_polygon_free": (
            "Click vertices to draw a custom closed polygon shape; "
            "double-click or press Enter to close."
        ),
        "ext_tip_cloud": (
            "Draw an architectural revision cloud box to highlight drawing changes."
        ),
        "ext_tip_shapes": (
            "Pick preset geometric shapes: Rectangle, Square, Ellipse, Circle, "
            "or regular N-sided polygons."
        ),
        "ext_tip_custom_shapes": (
            "Insert previously saved custom vector shapes or save the currently selected shape "
            "to your library."
        ),
        "ext_tip_shape_dim": (
            "Insert a shape with exact real-world dimensions "
            "computed from the active drawing scale."
        ),
        "ext_tip_pencil": (
            "Sketch crisp textured freehand graphite strokes on the vector paint layer."
        ),
        "ext_tip_pen": (
            "Draw smooth clean ink lines ideal for signatures and quick redline markups."
        ),
        "ext_tip_fineliner": (
            "Draw ultra-precise uniform fine lines for technical sketching."
        ),
        "ext_tip_brush": (
            "Paint soft tapered brush strokes with adjustable width and opacity."
        ),
        "ext_tip_crayon": "Draw dry textured crayon strokes for expressive sketching.",
        "ext_tip_watercolor": (
            "Paint translucent layered watercolor strokes that blend softly."
        ),
        "ext_tip_marker": "Draw bold chisel-tip marker strokes for vivid emphasis.",
        "ext_tip_spray": "Apply soft stippled airbrush spray particles along the cursor path.",
        "ext_tip_eraser": (
            "Erase freehand paint strokes cleanly without touching PDF content or vector overlays."
        ),
        "ext_tip_dual_color": (
            "Click the inactive swatch to swap instantly between two colors, "
            "or click the active swatch to pick a new color."
        ),
        "ext_tip_recent_colors": (
            "Click any of the 4 recent color swatches to immediately apply it "
            "to the active drawing tool."
        ),
        "ext_tip_brush_size": (
            "Adjust the stroke thickness in pixels for the active freehand drawing tool."
        ),
        "ext_tip_brush_opacity": (
            "Adjust stroke opacity (5%–100%) for the active freehand drawing tool."
        ),
        "ext_tip_stamp": (
            "Click to place the active stamp on the page, or click the side arrow "
            "to choose presets, custom stamps, or open the Stamp Manager."
        ),
        "ext_tip_redact": (
            "Draw a permanent redaction box that securely removes underlying PDF content on export."
        ),
        "ext_tip_flatten_item": (
            "Permanently bake only the currently selected measurement, stamp, or comment "
            "into the page content (undoable before save)."
        ),
        "ext_tip_calibrate": (
            "Pick two points of a known dimension on the drawing to compute the exact file scale."
        ),
        "ext_tip_distance": (
            "Measure the linear distance between two points "
            "(hold Ctrl to snap angles, Shift to snap edges)."
        ),
        "ext_tip_polyline": (
            "Measure cumulative length along multiple connected segments; double-click to finish."
        ),
        "ext_tip_area": (
            "Measure polygon area and perimeter in calibrated real-world units; "
            "double-click to close."
        ),
        "ext_tip_angle": (
            "Click three points (arm 1, vertex, arm 2) to measure the interior angle in degrees."
        ),
        "ext_tip_scale_combo": (
            "Select a standard CAD/architectural scale ratio (1:1 to 1:500) "
            "applied to default-scale measurements."
        ),
        "ext_tip_unit_combo": (
            "Select the display unit (m, cm, mm) for measurements and live line length readouts."
        ),
        "ext_tip_new_tab": "Open another PDF file in a separate isolated document tab.",
        "ext_tip_first_page": "Jump immediately to the first page of the active document.",
        "ext_tip_prev_page": "Go to the previous page of the active document.",
        "ext_tip_page_spin": "Type a page number or use the arrows to jump directly to any page.",
        "ext_tip_next_page": "Go to the next page of the active document.",
        "ext_tip_last_page": "Jump immediately to the last page of the active document.",
        "ext_tip_zoom_slider": (
            "Drag smoothly along the logarithmic slider to zoom from 10% up to 6400%."
        ),
        "ext_tip_cursor_coords": (
            "Live cursor position on the active PDF page expressed in millimeters "
            "from the top-left corner."
        ),
        "ext_tip_doc_info": (
            "Active document filename, physical sheet size in millimeters, "
            "and current drawing scale."
        ),
        "ext_tip_bs_back": (
            "Close the File menu and return to your active document workspace (Esc)."
        ),
        "ext_tip_bs_open": (
            "Browse for PDF files on disk or reopen a recently viewed document."
        ),
        "ext_tip_bs_save": (
            "Save a non-destructive copy of the active document without overwriting the original."
        ),
        "ext_tip_bs_save_as": (
            "Choose a new filename and folder to export a copy of the active PDF."
        ),
        "ext_tip_bs_print": (
            "Preview and print all or selected pages of the active PDF document."
        ),
        "ext_tip_bs_proc_cur": (
            "Send the currently open document (including unsaved edits) "
            "directly to PDF Processing Studio."
        ),
        "ext_tip_bs_new": (
            "Create a new blank multi-page PDF document in standard ISO/Letter formats (A4–A0)."
        ),
        "ext_tip_bs_proc": (
            "Open batch PDF tools: Compress, Convert, Pages, Split & Merge, "
            "Rotate, Reorder, Flatten, and Watermark."
        ),
        "ext_tip_bs_props": (
            "Inspect file path, disk size, page dimensions, scale, metadata, "
            "and overlay counts for the active PDF."
        ),
        "ext_tip_bs_close": (
            "Close the currently active document tab (prompts if there are unsaved changes)."
        ),
        "ext_tip_bs_close_all": (
            "Close all open document tabs (prompts if any tab has unsaved changes)."
        ),
        "ext_tip_bs_prefs": (
            "Configure theme, language, snapping grid mode, beta native object detection, "
            "and shortcuts."
        ),
    },
    "pl": {
        # App header & common
        "app_title": "Pedro-Editor v0.3.0-m8",
        "header_subtitle": "Narzędzie PDF offline — przetwarzanie niedestrukcyjne",
        "language_label": "Język:",
        "theme_label": "Motyw:",
        "theme_system": "Systemowy",
        "theme_light": "Jasny",
        "theme_dark": "Ciemny",
        "shortcuts_btn": "Skróty (F1)",
        "shortcuts_dialog_title": "Skróty klawiszowe",
        "shortcuts_col_key": "Skrót",
        "shortcuts_col_action": "Akcja",
        "sc_open": "Otwórz plik PDF",
        "sc_save": "Zapisz kopię z adnotacjami...",
        "sc_help": "Pokaż ściągawkę skrótów klawiszowych",
        "sc_undo_redo": "Cofnij / Ponów",
        "sc_copy_paste": "Kopiuj / Wklej obiekty lub schowek",
        "sc_duplicate": "Duplikuj zaznaczone obiekty",
        "sc_group": "Grupuj / Rozgrupuj zaznaczone obiekty",
        "sc_lock": "Zablokuj / Odblokuj zaznaczone obiekty",
        "sc_delete": "Usuń zaznaczone obiekty",
        "sc_escape": "Przerwij aktywne przeciąganie, obrót lub rysowanie",
        "sc_zoom": "Płynny zoom pod kursorem",
        "sc_fit": "Dopasuj stronę / Dopasuj szerokość",
        "sc_grid_snap": "Przyciąganie do siatki obiektu lub strony",
        "sc_edge_snap": "Magnetyczne stykanie krawędzi z innymi obiektami",
        "sc_rot_snap": "Obrót co 10° względem obecnego kąta",
        "sc_rot_snap_global": "Obrót co 10° względem kąta globalnego",
        "sc_mode_nav": "Narzędzie Zaznaczanie / Przesuwanie",
        "sc_mode_measure": "Narzędzie Odległość / Polilinia / Powierzchnia",
        "sc_mode_annotate": "Pieczątka / Tekst / Zakreślacz / Redakcja",
        "viewer_recent_files": "Ostatnie",
        "viewer_recent_empty": "(Brak ostatnich plików)",
        "viewer_recent_clear": "Wyczyść ostatnie pliki",
        "viewer_recent_missing": "Nie znaleziono pliku: {path}",
        "viewer_send_to": "Wyślij do...",
        "viewer_send_compress": "Kompresja PDF",
        "viewer_send_convert": "Konwersja PDF → Obrazy",
        "viewer_send_pages": "Strony (Wyodrębnij / Usuń / Puste)",
        "viewer_send_split": "Podziel PDF",
        "viewer_send_rotate": "Obrót stron",
        "viewer_send_reorder": "Zmiana kolejności stron",
        "viewer_send_flatten": "Spłaszczanie PDF",
        "viewer_send_watermark": "Znaki wodne i numeracja",
        "lang_pl": "Polski (PL)",
        "lang_en": "English (EN)",
        "browse_file": "Przeglądaj...",
        "browse_dir": "Wybierz folder...",
        "browse_files": "Dodaj pliki...",
        "clear_list": "Wyczyść",
        "input_pdf": "Wejściowy PDF:",
        "output_pdf": "Wyjściowy PDF:",
        "output_dir": "Folder wyjściowy:",
        "password": "Hasło (opcjonalnie):",
        "password_placeholder": "Zostaw puste, jeśli plik nie jest zaszyfrowany",
        "allow_overwrite": "Zezwól na nadpisanie pliku wyjściowego (nigdy wejściowego)",
        "page_range": "Zakres stron (opcjonalnie):",
        "page_range_placeholder": "np. 1,3,5-7 (puste = wszystkie)",
        "page_range_required_placeholder": "np. 1,3,5-7",
        "dpi": "DPI:",
        "jpeg_quality": "Jakość JPEG:",
        "ready": "Gotowy.",
        "running": "Przetwarzanie w tle...",
        "status_group": "Status / Raport wynikowy",
        "open_output_folder": "Otwórz folder wyjściowy",
        "report_show": "Raport ▲",
        "report_hide": "Ukryj raport ▼",
        "no_output_folder": "Brak folderu wyjściowego do otwarcia.",
        "validation_error": "Błąd danych wejściowych",
        "error_title": "Błąd",
        "report_operation": "Operacja",
        "report_status": "Status",
        "report_outputs": "Pliki wyjściowe",
        "report_warnings": "Ostrzeżenia",
        "report_metrics": "Metryki",
        "report_compression_summary": "Rozmiar: {before} -> {after} ({saved}, {pct}%)",
        "report_failed": "Operacja nie powiodła się: {error}",
        "dialog_open_pdf": "Wybierz plik PDF",
        "dialog_open_pdfs": "Wybierz pliki PDF",
        "dialog_save_pdf": "Zapisz wyjściowy PDF jako",
        "dialog_open_images": "Wybierz pliki graficzne",
        "dialog_select_dir": "Wybierz folder wyjściowy",
        "filter_pdf": "Pliki PDF (*.pdf);;Wszystkie pliki (*.*)",
        "filter_images": (
            "Obrazy (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp);;Wszystkie pliki (*.*)"
        ),
        "filter_stamp_images": (
            "Obrazy pieczątek (*.png *.jpg *.jpeg *.tif *.tiff *.bmp *.webp *.svg);;"
            "Wszystkie pliki (*.*)"
        ),
        "err_missing_input_pdf": "Wybierz wejściowy plik PDF.",
        "err_missing_output_pdf": "Podaj ścieżkę wyjściowego pliku PDF.",
        "err_missing_output_dir": "Wybierz folder wyjściowy.",
        "err_missing_page_spec": "Podaj co najmniej jedną stronę lub zakres.",
        "err_missing_images": "Dodaj co najmniej jeden plik obrazu.",
        "err_min_merge_pdfs": "Dodaj co najmniej 2 pliki PDF do połączenia.",
        "err_invalid_order": (
            "Kolejność stron musi być listą dodatnich liczb oddzielonych przecinkami (np. 3,1,2)."
        ),
        "err_invalid_ranges": (
            "Podaj jeden lub więcej zakresów oddzielonych średnikiem (np. 1-2;3-4)."
        ),
        # Tabs
        "tab_viewer": "Podgląd i Edycja",
        "tab_compress": "Kompresja",
        "tab_convert": "Konwersja",
        "tab_pages": "Strony",
        "tab_split_merge": "Podziel i połącz",
        "tab_rotate": "Obrót",
        "tab_reorder": "Kolejność",
        "tab_flatten": "Spłaszczanie",
        "tab_watermark": "Znaki wodne i numeracja",
        # Tab 1: Compress
        "compress_group": "Kompresja PDF",
        "compress_preset": "Profil:",
        "compress_preset_light": "Lekka (200 DPI, Q85)",
        "compress_preset_balanced": "Zrównoważona (150 DPI, Q72)",
        "compress_preset_strong": "Silna (110 DPI, Q55)",
        "compress_preset_scan_grayscale": "Skan (skala szarości, 150 DPI, Q65)",
        "compress_override_dpi": "Nadpisz DPI",
        "compress_override_quality": "Nadpisz jakość JPEG",
        "compress_grayscale": "Konwertuj obrazy do skali szarości",
        "compress_strip_metadata": "Usuń metadane dokumentu",
        "compress_run": "Kompresuj PDF",
        "compress_tooltip": (
            "Zmniejsz rozdzielczość i skompresuj obrazy rastrowe z zachowaniem "
            "przezroczystości i adnotacji."
        ),
        # Tab 2: Convert
        "convert_pdf_to_img_group": "PDF → Obrazy",
        "convert_img_format": "Format wyjściowy:",
        "convert_prefix": "Prefiks nazwy pliku (opcjonalnie):",
        "convert_prefix_placeholder": "Domyślnie nazwa pliku PDF",
        "convert_pdf_to_img_run": "Eksportuj obrazy",
        "convert_pdf_to_img_tooltip": (
            "Wyrenderuj wybrane strony PDF do formatów PNG, JPG, TIFF lub WebP."
        ),
        "convert_img_to_pdf_group": "Obrazy → PDF",
        "convert_input_images": "Obrazy wejściowe:",
        "convert_page_size": "Rozmiar strony:",
        "convert_page_size_auto": "Auto (dopasuj do obrazu)",
        "convert_img_to_pdf_run": "Utwórz PDF",
        "convert_img_to_pdf_tooltip": (
            "Połącz obrazy rastrowe (w tym wielostronicowe TIFF) w jeden plik PDF."
        ),
        # Tab 3: Pages
        "pages_group": "Zarządzanie stronami",
        "pages_action": "Akcja:",
        "pages_action_extract": "Wyodrębnij wybrane strony",
        "pages_action_delete": "Usuń wybrane strony",
        "pages_action_remove_blank": "Usuń puste strony",
        "pages_spec": "Strony (numeracja od 1):",
        "pages_blank_group": "Ustawienia wykrywania pustych stron",
        "pages_white_threshold": "Próg bieli (100-254):",
        "pages_max_ink_ratio": "Maks. udział tuszu (0.0-0.5):",
        "pages_margin_ratio": "Margines kadrowania (0.0-0.24):",
        "pages_render_dpi": "DPI wykrywania:",
        "pages_run": "Wykonaj operację na stronach",
        "pages_tooltip": "Wyodrębniaj, usuwaj lub automatycznie eliminuj puste zeskanowane strony.",
        # Tab 4: Split & Merge
        "split_group": "Podziel PDF",
        "split_mode": "Tryb podziału:",
        "split_mode_single_pages": "Pojedyncze strony",
        "split_mode_every_n": "Co N stron",
        "split_mode_ranges": "Własne zakresy",
        "split_chunk_size": "Liczba stron na plik (N):",
        "split_ranges": "Zakresy (oddzielone ;):",
        "split_ranges_placeholder": "np. 1-2;3-5;6",
        "split_run": "Podziel PDF",
        "split_tooltip": "Podziel plik PDF na wiele plików w folderze wyjściowym.",
        "merge_group": "Połącz pliki PDF",
        "merge_input_pdfs": "Pliki PDF (w kolejności):",
        "merge_run": "Połącz PDF",
        "merge_tooltip": "Połącz dwa lub więcej plików PDF w kolejności listy w jeden dokument.",
        # Tab 5: Rotate
        "rotate_group": "Obrót stron",
        "rotate_angle": "Kąt obrotu (zgodnie z zegarem):",
        "rotate_run": "Obróć PDF",
        "rotate_tooltip": (
            "Obróć wybrane lub wszystkie strony zgodnie z ruchem wskazówek zegara "
            "o 90°, 180° lub 270°."
        ),
        # Tab 6: Reorder
        "reorder_group": "Zmiana kolejności stron",
        "reorder_order": "Nowa kolejność stron (od 1):",
        "reorder_order_placeholder": "np. 3,1,2",
        "reorder_run": "Zmień kolejność",
        "reorder_tooltip": "Ustaw wszystkie strony według dokładnej permutacji numerowanej od 1.",
        # Tab 7: Flatten
        "flatten_group": "Spłaszczanie PDF",
        "flatten_mode": "Tryb:",
        "flatten_mode_vector": "Wektorowy (zachowaj ostrość)",
        "flatten_mode_raster": "Rastrowy (renderuj do obrazów)",
        "flatten_annots": "Spłaszcz adnotacje / komentarze",
        "flatten_widgets": "Spłaszcz pola formularza (widżety)",
        "flatten_raster_dpi": "DPI rastra:",
        "flatten_run": "Spłaszcz PDF",
        "flatten_tooltip": "Wypal adnotacje, pola formularzy i warstwy w statyczną treść strony.",
        # Tab 0: Viewer & Editor
        "viewer_open_pdf": "Otwórz PDF...",
        "viewer_save_copy": "Zapisz kopię jako...",
        "viewer_flatten_on_save": "Spłaszcz przy zapisie",
        "viewer_fit_width": "Dopasuj szerokość",
        "viewer_fit_page": "Dopasuj stronę",
        "viewer_no_document": "Brak otwartego dokumentu",
        "viewer_pages_title": "Strony",
        "viewer_thumb_rotate": "Obróć 90°",
        "viewer_thumb_up": "W górę",
        "viewer_thumb_down": "W dół",
        "viewer_thumb_delete": "Usuń",
        "viewer_mode_select": "Zaznaczanie",
        "ribbon_home": "Główne",
        "ribbon_comment": "Komentarze",
        "ribbon_measure": "Pomiary",
        "ribbon_processing": "Przetwarzanie PDF",
        "ribbon_use_open_pdf": "Użyj otwartego PDF",
        "viewer_mode_typewriter": "Maszyna",
        "viewer_mode_underline": "Podkreślenie",
        "viewer_mode_strikethrough": "Przekreślenie",
        "viewer_mode_line": "Linia",
        "viewer_mode_pencil": "Ołówek",
        "viewer_mode_pen": "Długopis",
        "viewer_mode_fineliner": "Cienkopis",
        "viewer_mode_brush": "Pędzel",
        "viewer_mode_crayon": "Kredka",
        "viewer_mode_watercolor": "Akwarela",
        "viewer_mode_marker": "Mazak",
        "viewer_mode_spray": "Spray",
        "viewer_mode_eraser": "Gumka",
        "viewer_brush_color": "Kolor",
        "viewer_brush_size": "Grubość:",
        "viewer_brush_opacity": "Krycie:",
        "viewer_new_doc_tab": "Otwórz kolejny PDF w nowej karcie",
        "viewer_props_params": "Parametry",
        "proc_preview_title": "Podgląd dokumentu",
        "proc_thumbs_title": "Wybierz strony",
        "proc_sel_all": "Wszystkie",
        "proc_sel_none": "Żadne",
        "proc_sel_invert": "Odwróć",
        "proc_sel_summary": "Wybrano: {spec}",
        "proc_drop_hint": "Upuść plik PDF tutaj lub wybierz go w panelu narzędzia",
        "viewer_mode_polyline_shape": "Łamana",
        "viewer_mode_polygon": "Wielokąt",
        "viewer_mode_cloud": "Chmurka",
        "viewer_mode_angle": "Kąt",
        "viewer_shapes_btn": "Kształty",
        "viewer_custom_shapes_btn": "Własne",
        "viewer_shape_by_dim": "Wg wymiarów...",
        "viewer_shape_save_custom": "Zapisz zaznaczony jako własny...",
        "viewer_shape_delete_custom": "Usuń własny kształt",
        "viewer_shape_prompt_title": "Zapisz własny kształt",
        "viewer_shape_prompt_label": "Nazwa kształtu:",
        "viewer_shape_saved": "Zapisano kształt: {name}",
        "viewer_shape_custom_empty": "(Brak własnych kształtów)",
        "shape_rect": "Prostokąt",
        "shape_square": "Kwadrat",
        "shape_ellipse": "Owal",
        "shape_circle": "Koło",
        "shape_triangle": "Trójkąt (3)",
        "shape_pentagon": "Pięciokąt (5)",
        "shape_hexagon": "Sześciokąt (6)",
        "shape_octagon": "Ośmiokąt (8)",
        "shape_polygon": "Wielokąt foremny (N)",
        "shape_cloud": "Chmurka rewizyjna",
        "shape_dlg_title": "Nowy kształt wg wymiarów",
        "shape_dlg_kind": "Kształt:",
        "shape_dlg_sides": "Liczba boków (N):",
        "shape_dlg_width": "Szerokość:",
        "shape_dlg_height": "Wysokość:",
        "shape_dlg_preview": "Rozmiar na stronie:",
        "viewer_annot_rotation": "Obrót:",
        "viewer_annot_width": "Szerokość:",
        "viewer_annot_height": "Wysokość:",
        "viewer_annot_save_custom": "Zapisz jako własny kształt...",
        "viewer_copy": "Kopiuj",
        "viewer_duplicate": "Duplikuj",
        "viewer_grid_object": "Siatka: Obiekt",
        "viewer_grid_global": "Siatka: Strona",
        "viewer_grid_tooltip": (
            "Przełącz siatkę przyciągania (Ctrl) między układem obróconego obiektu "
            "a globalną siatką strony"
        ),
        "viewer_mode_pan": "Przesuwanie",
        "viewer_mode_calibrate": "Kalibracja",
        "viewer_mode_distance": "Odległość",
        "viewer_mode_polyline": "Polilinia",
        "viewer_mode_area": "Powierzchnia",
        "viewer_mode_stamp": "Pieczątka",
        "viewer_toggle_thumbs": "Miniatury",
        "viewer_toggle_props": "Właściwości",
        "viewer_close_panel": "Zamknij panel",
        "viewer_float_panel": "Odepnij / zadokuj panel",
        "viewer_props_title": "Właściwości",
        "viewer_props_edit_stamp": "Edycja pieczątki",
        "viewer_props_edit_measurement": "Edycja pomiaru",
        "viewer_props_done_edit": "Gotowe",
        "viewer_scale_group": "Skala i pomiary",
        "viewer_scale_preset": "Skala rysunku:",
        "viewer_scale_active": "Aktywna skala:",
        "viewer_scale_custom": "Własna",
        "viewer_scale_set_default": "Ustaw jako domyślną skalę dla pliku",
        "viewer_unit": "Jednostka:",
        "viewer_meas_group": "Właściwości pomiaru",
        "viewer_meas_label_override": "Własna etykieta:",
        "viewer_meas_label_placeholder": "Obliczana automatycznie",
        "viewer_meas_line_width": "Grubość linii:",
        "viewer_meas_ref_length": "Długość referencyjna:",
        "viewer_meas_apply_scale": "Zastosuj skalę z odcinka",
        "viewer_calibrate_dialog_title": "Kalibracja skali",
        "viewer_calibrate_dialog_prompt": (
            "Podaj rzeczywistą długość zaznaczonego odcinka ({unit}):"
        ),
        "viewer_stamp_group": "Kreator pieczątek",
        "viewer_stamp_kind": "Typ:",
        "viewer_stamp_kind_preset": "Gotowa",
        "viewer_stamp_kind_text": "Własny tekst",
        "viewer_stamp_kind_image": "Obraz / SVG",
        "viewer_stamp_preset": "Wzór:",
        "viewer_stamp_text": "Tekst:",
        "viewer_stamp_text_placeholder": "Wpisz tekst pieczątki...",
        "viewer_stamp_image": "Obraz:",
        "viewer_stamp_include_date": "Dołącz datę",
        "viewer_stamp_signer": "Podpis:",
        "viewer_stamp_signer_placeholder": "Opcjonalne imię / uprawnienia",
        "viewer_stamp_size": "Rozmiar (S×W):",
        "viewer_stamp_rotation": "Obrót:",
        "viewer_stamp_opacity": "Krycie:",
        "viewer_stamp_as_annot": "Zapisz jako edytowalną adnotację PDF",
        "viewer_stamp_from_selection": "Z zaznaczenia...",
        "viewer_stamp_from_file": "Z pliku...",
        "viewer_stamp_save_ctx": "Zapisz jako stempel...",
        "viewer_stamp_custom_section": "Własne stemple",
        "viewer_stamp_custom_empty": "(Brak własnych stempli)",
        "viewer_stamp_delete_custom": "Usuń własny stempel",
        "viewer_stamp_manage": "Zarządzaj stemplami...",
        "viewer_stamp_mgr_title": "Menedżer i kreator stempli",
        "viewer_stamp_mgr_use": "Użyj stempla",
        "viewer_stamp_mgr_rename": "Zmień nazwę",
        "viewer_stamp_mgr_save": "Zapisz do Moich stempli",
        "viewer_stamp_mgr_place": "Wstaw na stronę",
        "viewer_stamp_mgr_tab_text": "Pieczątka tekstowa",
        "viewer_stamp_mgr_tab_file": "Obraz / SVG",
        "viewer_stamp_mgr_name": "Nazwa:",
        "viewer_stamp_mgr_subtitle": "Podtytuł:",
        "viewer_stamp_mgr_preview": "Podgląd",
        "viewer_stamp_color": "Kolor stempla:",
        "viewer_stamp_recolor": "Przekolorowanie:",
        "viewer_stamp_replace_color": "Zamiana koloru:",
        "viewer_stamp_replace_from": "Z:",
        "viewer_stamp_replace_to": "Na:",
        "viewer_stamp_replace_tol": "Tolerancja:",
        "viewer_annot_line_color": "Kolor linii:",
        "viewer_kind_line": "Linia",
        "viewer_kind_arrow": "Strzałka",
        "viewer_kind_polyline": "Polilinia",
        "viewer_kind_rect": "Prostokąt",
        "viewer_kind_ellipse": "Elipsa",
        "viewer_kind_polygon": "Wielokąt",
        "viewer_kind_cloud": "Chmurka",
        "viewer_kind_text": "Tekst",
        "viewer_kind_typewriter": "Maszyna",
        "viewer_kind_callout": "Dymek",
        "viewer_kind_highlight": "Zakreślacz",
        "viewer_kind_underline": "Podkreślenie",
        "viewer_kind_strikethrough": "Przekreślenie",
        "viewer_kind_pencil": "Ołówek",
        "viewer_kind_note": "Notatka",
        "viewer_kind_distance": "Odległość",
        "viewer_kind_area": "Powierzchnia",
        "viewer_kind_angle": "Kąt",
        "viewer_stamp_prompt_title": "Nowy własny stempel",
        "viewer_stamp_prompt_label": "Nazwa stempla:",
        "viewer_stamp_preset_section": "Wbudowane szablony",
        "viewer_overlays_group": "Nakładki (pomiary i pieczątki)",
        "viewer_delete_overlay": "Usuń zaznaczone",
        "viewer_clear_overlays": "Wyczyść wszystko",
        "viewer_err_empty_stamp_text": "Wpisz tekst pieczątki przed umieszczeniem.",
        "viewer_err_missing_stamp_image": "Wybierz plik obrazu pieczątki przed umieszczeniem.",
        "viewer_undo": "Cofnij",
        "viewer_redo": "Ponów",
        "viewer_paste": "Wklej",
        "viewer_mode_text": "Tekst",
        "viewer_mode_callout": "Objaśnienie",
        "viewer_mode_arrow": "Strzałka",
        "viewer_mode_highlight": "Zakreślacz",
        "viewer_mode_note": "Notatka",
        "viewer_mode_redact": "Redakcja",
        "viewer_bookmarks_title": "Zakładki",
        "viewer_bookmark_add": "Dodaj",
        "viewer_bookmark_delete": "Usuń",
        "viewer_bookmark_prompt_title": "Nowa zakładka",
        "viewer_bookmark_prompt_label": "Tytuł zakładki:",
        "viewer_meas_new_independent": "Oddziel skalę nowego pomiaru od skali domyślnej pliku",
        "viewer_meas_independent": "Niezależna skala (nie zmieniaj ze skalą pliku)",
        "viewer_annot_group": "Właściwości adnotacji",
        "viewer_annot_text": "Treść:",
        "viewer_annot_font_size": "Rozmiar czcionki:",
        "viewer_annot_opacity": "Krycie:",
        "viewer_redact_group": "Właściwości redakcji",
        "viewer_redact_overlay": "Tekst zastępczy:",
        "viewer_group_btn": "Grupuj",
        "viewer_ungroup_btn": "Rozgrupuj",
        "viewer_lock_btn": "Zablokuj / Odblokuj",
        "viewer_z_front": "Na wierzch",
        "viewer_z_forward": "Wyżej",
        "viewer_z_backward": "Niżej",
        "viewer_z_back": "Na spód",
        "watermark_group": "Znak wodny (tekst / obraz)",
        "watermark_text": "Tekst:",
        "watermark_text_placeholder": "np. POUFNE / ROBOCZE",
        "watermark_image": "Obraz (opcjonalnie):",
        "watermark_opacity": "Krycie (%):",
        "watermark_rotation": "Obrót (°):",
        "watermark_font_size": "Rozmiar czcionki:",
        "watermark_tiled": "Powielaj kafelkowo na całej stronie",
        "watermark_run": "Dodaj znak wodny",
        "watermark_tooltip": "Dodaj półprzezroczysty obrócony znak wodny z tekstu lub obrazu.",
        "numbers_group": "Numeracja stron",
        "numbers_template": "Szablon:",
        "numbers_position": "Pozycja:",
        "numbers_pos_bottom_center": "Dół — środek",
        "numbers_pos_bottom_right": "Dół — prawo",
        "numbers_pos_bottom_left": "Dół — lewo",
        "numbers_pos_top_center": "Góra — środek",
        "numbers_pos_top_right": "Góra — prawo",
        "numbers_pos_top_left": "Góra — lewo",
        "numbers_start": "Numer początkowy:",
        "numbers_run": "Dodaj numerację stron",
        "numbers_tooltip": "Wstaw sformatowaną numerację w nagłówku lub stopce stron.",
        "err_missing_watermark": "Wpisz tekst znaku wodnego lub wybierz plik obrazu.",
        "viewer_reset_layout": "Resetuj układ",
        "viewer_ctx_properties": "Właściwości...",
        "viewer_ctx_layer": "Warstwa",
        "viewer_ctx_lock": "Zablokuj",
        "viewer_ctx_unlock": "Odblokuj",
        "viewer_meas_cat_scale": "Skala",
        "viewer_meas_cat_length": "Długość",
        "viewer_meas_cat_visual": "Efekty wizualne",
        "viewer_meas_exact_length": "Dokładna długość:",
        "viewer_meas_apply_length": "Ustaw długość",
        "viewer_meas_line_style": "Rodzaj linii:",
        "viewer_line_solid": "Ciągła",
        "viewer_line_dashed": "Przerywana",
        "viewer_line_dotted": "Kropkowana",
        "viewer_line_wavy": "Falowana",
        "viewer_line_double": "Podwójna",
        "viewer_meas_line_color": "Kolor linii:",
        "viewer_meas_line_opacity": "Przezroczystość:",
        "viewer_meas_comment": "Komentarz:",
        "viewer_choose_color": "Kolor...",
        "viewer_annot_font_family": "Czcionka:",
        "viewer_annot_style": "Styl:",
        "viewer_annot_align": "Wyrównanie:",
        "viewer_align_left": "Do lewej",
        "viewer_align_center": "Wyśrodkuj",
        "viewer_align_right": "Do prawej",
        "viewer_align_justify": "Wyjustuj",
        "viewer_annot_text_color": "Kolor tekstu:",
        "viewer_annot_bg_color": "Kolor tła:",
        "viewer_annot_bg_opacity": "Krycie tła:",
        "viewer_annot_line_width": "Grubość linii:",
        "viewer_redact_fill_color": "Kolor wypełnienia:",
        "ribbon_view": "Widok",
        "ribbon_file": "Plik",
        "grp_tools": "Narzędzia",
        "grp_view": "Widok",
        "grp_content_beta": "Zawartość (Beta)",
        "grp_comments": "Komentarze",
        "grp_zoom": "Powiększenie",
        "grp_page": "Strona",
        "grp_panels": "Panele",
        "grp_grid_appearance": "Siatka i widok",
        "grp_text_notes": "Tekst i notatki",
        "grp_markup": "Oznaczenia",
        "grp_lines_shapes": "Linie i kształty",
        "grp_drawing": "Rysowanie",
        "grp_stamps_redact": "Stemple i redakcja",
        "grp_objects": "Obiekty",
        "grp_measurements": "Pomiary",
        "grp_scale_units": "Skala i jednostki",
        "grp_shapes": "Kształty",
        "view_zoom_in": "Powiększ",
        "view_zoom_out": "Pomniejsz",
        "view_zoom_100": "100%",
        "view_rotate_left": "Obróć L",
        "view_rotate_right": "Obróć P",
        "view_status_bar": "Pasek statusu",
        "view_fullscreen": "Pełny ekran",
        "viewer_flatten_item": "Spłaszcz element",
        "viewer_flatten_item_tip": "Trwale wtop tylko zaznaczony element w treść strony",
        "native_edit_text": "Wykryj tekst",
        "native_edit_text_tip": (
            "Zaznacz prostokątem obszar na stronie, aby wykryć tekst PDF i skopiować go"
        ),
        "native_edit_objects": "Wykryj obiekty",
        "native_edit_objects_tip": (
            "Zaznacz prostokątem obszar na stronie, aby wykryć wektory, obrazy i adnotacje PDF"
        ),
        "native_edit_group": "Wykryte obiekty PDF",
        "native_field_count": "Wykryto:",
        "native_field_kind": "Typ:",
        "native_field_text": "Tekst:",
        "native_field_font": "Czcionka:",
        "native_apply_btn": "Kopiuj do schowka",
        "native_delete_btn": "Skopiuj zaznaczony jako obiekt edytowalny",
        "native_convert_all_btn": "Skopiuj wykryte jako obiekty edytowalne",
        "native_convert_selected_btn": "Skopiuj zaznaczony jako obiekt edytowalny",
        "native_restore_btn": "Wyczyść wykryte",
        "native_clear_detected_btn": "Wyczyść wykryte",
        "native_area_text_hint": "Zaznacz prostokątem obszar do wykrycia tekstu (Esc – anuluj)",
        "native_area_objects_hint": (
            "Zaznacz prostokątem obszar do wykrycia obiektów (Esc – anuluj)"
        ),
        "native_area_empty_hud": "Brak obiektów w zaznaczonym obszarze",
        "native_area_found_hud": "Wykryto: {count}",
        "native_copied_hud": "Skopiowano do schowka",
        "native_cloned_hud": "Skopiowano jako obiekt edytowalny",
        "native_cloned_many_hud": "Skopiowano {count} obiektów edytowalnych",
        "bs_print": "Drukuj",
        "print_title": "Drukowanie PDF",
        "print_printer": "Drukarka:",
        "print_copies": "Liczba kopii:",
        "print_collate": "Sortuj kopie",
        "print_pages_group": "Zakres stron",
        "print_pages_all": "Wszystkie strony",
        "print_pages_current": "Bieżąca strona",
        "print_pages_range": "Zakres własny:",
        "print_orientation": "Orientacja:",
        "print_orient_auto": "Automatyczna",
        "print_orient_portrait": "Pionowa",
        "print_orient_landscape": "Pozioma",
        "print_scaling": "Skalowanie:",
        "print_scale_fit": "Dopasuj do strony",
        "print_scale_actual": "Rzeczywisty rozmiar (100%)",
        "print_scale_shrink": "Zmniejsz za duże strony",
        "print_color_mode": "Kolor:",
        "print_color": "Kolorowy",
        "print_grayscale": "Skala szarości",
        "print_preview_title": "Podgląd wydruku",
        "print_run_btn": "Drukuj",
        "print_sys_dialog_btn": "Okno systemowe...",
        "print_no_printers": "Nie znaleziono drukarek. Podłącz drukarkę lub użyj druku do PDF.",
        "print_success": "Wysłano stron do drukarki: {pages}.",
        "print_failed": "Błąd drukowania: {error}",
        "proc_tip_compress": (
            "Zmniejsza rozmiar pliku PDF za pomocą suwaka jakości, szacowania "
            "rozmiaru na żywo lub automatycznego limitu maksymalnego rozmiaru."
        ),
        "proc_tip_convert": (
            "Eksportuje strony PDF do obrazów PNG/JPG/TIFF/WebP lub łączy obrazy "
            "(w tym wielostronicowe pliki TIFF) w nowy dokument PDF."
        ),
        "proc_tip_pages": (
            "Wyodrębnia wybrane strony, usuwa zbędne lub automatycznie wykrywa "
            "i usuwa puste zeskanowane strony."
        ),
        "proc_tip_split_merge": (
            "Dzieli PDF na pojedyncze strony, paczki lub zakresy albo łączy "
            "wiele plików PDF w jeden dokument."
        ),
        "proc_tip_rotate": (
            "Trwale obraca wszystkie lub zaznaczone strony o 90°, 180° lub 270° "
            "do nowej kopii PDF (bez nadpisywania oryginału)."
        ),
        "proc_tip_reorder": (
            "Zmienia kolejność stron według podanej listy (np. 3,1,2) "
            "bez modyfikacji pliku źródłowego."
        ),
        "proc_tip_flatten": (
            "Trwale wtapia komentarze, formularze, pieczątki i warstwy w statyczną "
            "treść wektorową lub rastrową strony."
        ),
        "proc_tip_watermark": (
            "Dodaje półprzezroczyste znaki wodne (tekst lub obraz) oraz numerację "
            "stron w nagłówku lub stopce."
        ),
        "proc_tip_open": "Otwórz osobny plik PDF do przetwarzania wsadowego.",
        "proc_tip_new_blank": "Utwórz nowy pusty plik PDF i załaduj go do przetwarzania.",
        "proc_tip_use_open": "Załaduj do narzędzia dokument aktualnie otwarty w edytorze.",
        "proc_tip_back": "Wróć do interaktywnego edytora PDF.",
        "viewer_delete_short": "Usuń",
        "props_empty_hint": "Nie zaznaczono żadnego elementu do wyświetlenia właściwości.",
        "objects_dock_title": "Lista obiektów",
        "objects_dock_tip": "Lista wszystkich elementów, pomiarów i komentarzy bieżącego dokumentu",
        "objects_search_placeholder": "Szukaj obiektów...",
        "objects_filter_all": "Wszystkie",
        "objects_filter_meas": "Pomiary",
        "objects_filter_annot": "Komentarze",
        "objects_filter_stamp": "Pieczątki",
        "objects_filter_redact": "Redakcje",
        "objects_filter_flat": "Spłaszczone",
        "colors_recent": "Ostatnio używane kolory",
        "colors_quick": "Szybkie kolory",
        "colors_more": "Więcej kolorów...",
        "dual_color_slot1": "Kolor 1 (kliknij, aby przełączyć lub zmienić)",
        "dual_color_slot2": "Kolor 2 (kliknij, aby przełączyć lub zmienić)",
        "viewer_annot_underline_color": "Kolor podkreślenia",
        "disabled_reason_prefix": "Niedostępne",
        "reason_no_selection": "najpierw zaznacz element",
        "reason_need_two_items": "zaznacz co najmniej 2 elementy, aby zgrupować",
        "reason_not_grouped": "zaznaczony element nie należy do grupy",
        "reason_locked": "najpierw odblokuj element",
        "bs_back": "Wróć",
        "bs_open": "Otwórz",
        "bs_save_copy": "Zapisz kopię",
        "bs_save_as": "Zapisz jako...",
        "bs_process_current": "Przetwórz PDF i zapisz jako...",
        "bs_process_standalone": "Przetwarzanie PDF",
        "bs_new_doc": "Nowy dokument",
        "bs_new_doc_default_name": "Nowy_dokument",
        "bs_new_doc_group": "Utwórz pusty PDF",
        "bs_new_blank_quick": "Nowy pusty PDF",
        "bs_processing": "Przetwarzanie PDF",
        "bs_processing_desc": (
            "Uruchom operacje wsadowe na bieżącym dokumencie lub otwórz/utwórz osobny plik PDF."
        ),
        "bs_doc_props": "Właściwości dokumentu",
        "bs_doc_props_group": "Podsumowanie bieżącego dokumentu",
        "bs_close_doc": "Zamknij",
        "bs_close_all": "Zamknij wszystko",
        "bs_preferences": "Preferencje",
        "bs_preferences_group": "Ustawienia aplikacji",
        "bs_browse": "Przeglądaj...",
        "bs_recent_files": "Ostatnie pliki",
        "bs_recent_search": "Znajdź w ostatnich plikach...",
        "bs_page_format": "Format strony:",
        "bs_orientation": "Orientacja:",
        "bs_portrait": "Pionowa",
        "bs_landscape": "Pozioma",
        "bs_page_count": "Liczba stron:",
        "bs_create_open": "Utwórz i otwórz",
        "bs_prop_file": "Plik:",
        "bs_prop_path": "Ścieżka:",
        "bs_prop_size": "Rozmiar:",
        "bs_prop_pages": "Strony:",
        "bs_prop_page_size": "Wymiar strony:",
        "bs_prop_scale": "Skala:",
        "bs_prop_title": "Tytuł:",
        "bs_prop_author": "Autor:",
        "bs_prop_overlays": "Pom. / Adnot. / Piecz. / Spł.:",
        "bs_pref_theme": "Motyw:",
        "bs_pref_lang": "Język:",
        "bs_pref_grid": "Siatka przyciągania:",
        "grid_mode_object": "Siatka obróconego obiektu",
        "grid_mode_global": "Globalna siatka strony",
        "bs_exp_native_enable": "Włącz wykrywanie i kopiowanie obiektów PDF (Beta)",
        "bs_exp_native_note": (
            "Wykrywa istniejący tekst, adnotacje, obrazy i wektory na aktywnej stronie, "
            "aby łatwo kopiować je do schowka lub jako edytowalne elementy."
        ),
        "proc_back_to_editor": "Edytor",
        "proc_open_file_btn": "Otwórz PDF...",
        "proc_new_blank_btn": "Nowy pusty PDF",
        "compress_quality_pct": "Jakość (%):",
        "compress_estimate_prefix": "Szacowany rozmiar:",
        "compress_estimate_no_file": (
            "Wybierz plik PDF, aby zobaczyć szacowany rozmiar po kompresji."
        ),
        "compress_estimate_text_only": "PDF głównie tekstowy — niewielka oszczędność z obrazów.",
        "compress_estimate_err": "Nie udało się oszacować rozmiaru dla tego pliku.",
        "compress_max_size_enable": "Ogranicz maksymalny rozmiar pliku:",
        "compress_max_size_label": "Maks. rozmiar:",
        "compress_target_hint": (
            "Automatycznie dobiera najwyższą jakość mieszczącą się w podanym limicie."
        ),
        # M17: Rich comment/label styling, end caps, live length, copy/paste style
        "viewer_label_style_group": "Styl komentarza / etykiety",
        "viewer_label_box_style_group": "Ramka i kształt",
        "viewer_label_caption": "Komentarz:",
        "viewer_label_caption_placeholder": "Opcjonalny opis linii...",
        "viewer_label_shape": "Kształt:",
        "viewer_label_shape_rect": "Prostokąt",
        "viewer_label_shape_rounded": "Zaokrąglony",
        "viewer_label_shape_pill": "Kapsułka",
        "viewer_label_shape_hexagon": "Sześciokąt",
        "viewer_label_shape_bubble": "Dymek",
        "viewer_label_shape_underline_only": "Podkreślenie",
        "viewer_label_shape_none": "Brak (sam tekst)",
        "viewer_label_opacity": "Krycie etykiety:",
        "viewer_label_bg_toggle": "Tło",
        "viewer_label_no_bg": "Bez tła",
        "viewer_label_bg_opacity": "Krycie tła:",
        "viewer_label_border_style": "Ramka:",
        "viewer_border_none": "Brak",
        "viewer_border_solid": "Ciągła",
        "viewer_border_dashed": "Przerywana",
        "viewer_border_dotted": "Kropkowana",
        "viewer_border_double": "Podwójna",
        "viewer_label_border_width": "Grubość ramki:",
        "viewer_label_border_color": "Kolor ramki:",
        "viewer_label_text_color": "Kolor tekstu:",
        "viewer_label_color_auto": "Auto (linia)",
        "viewer_label_reset_color_tip": "Przywróć kolor linii",
        "viewer_label_font": "Czcionka:",
        "viewer_label_bold_tip": "Pogrubienie",
        "viewer_label_italic_tip": "Kursywa",
        "viewer_label_align_with_line": "Obróć wzdłuż linii",
        "viewer_label_show_leader": "Linia odniesienia",
        "viewer_label_show_value": "Pokaż wartość pomiaru",
        "viewer_label_reset_pos": "Resetuj pozycję",
        "viewer_label_reset_pos_tip": "Przywróć domyślną pozycję etykiety (0, 0)",
        "viewer_meas_end_cap": "Zakończenia:",
        "viewer_annot_start_cap": "Grot pocz.:",
        "viewer_annot_end_cap": "Grot końc.:",
        "viewer_cap_none": "Brak",
        "viewer_cap_butt": "Kreska (|)",
        "viewer_cap_closed_arrow": "Strzałka pełna",
        "viewer_cap_open_arrow": "Strzałka otwarta",
        "viewer_cap_tick": "Ukos arch. (/)",
        "viewer_cap_dot": "Kropka (●)",
        "viewer_cap_diamond": "Romb (◆)",
        "viewer_annot_length": "Długość:",
        "viewer_copy_style": "Kopiuj styl",
        "viewer_paste_style": "Wklej styl",
        "viewer_style_copied_hud": "Skopiowano styl",
        "viewer_style_pasted_hud": "Zastosowano styl ({count})",
        "reason_no_style_source": "zaznacz pomiar lub adnotację, aby skopiować styl",
        "reason_no_copied_style": "najpierw skopiuj styl (Ctrl+Shift+C)",
        "reason_no_style_target": "zaznacz co najmniej jeden pomiar lub adnotację",
        # M18: UI polish, label rotation, extended tooltips, disabled reasons, unsaved dialog
        "viewer_label_rotation": "Obrót etykiety:",
        "viewer_label_reset_rot_tip": "Przywróć obrót etykiety do 0°",
        "colors_recent_short": "Ostatnie kolory",
        "reason_no_document": "najpierw otwórz dokument PDF",
        "reason_empty_clipboard": "schowek jest pusty",
        "reason_nothing_to_undo": "brak operacji do cofnięcia",
        "reason_nothing_to_redo": "brak operacji do ponowienia",
        "reason_cannot_flatten": "zaznacz pomiar, pieczątkę lub komentarz do spłaszczenia",
        "reason_first_page": "jesteś już na pierwszej stronie",
        "reason_last_page": "jesteś już na ostatniej stronie",
        "unsaved_title": "Niezapisane zmiany",
        "unsaved_single_msg": (
            "Dokument „{name}” zawiera niezapisane zmiany. Zapisać przed zamknięciem?"
        ),
        "unsaved_multi_msg": (
            "Następujące dokumenty zawierają niezapisane zmiany:\n{names}\n\n"
            "Zapisać zmiany przed zamknięciem?"
        ),
        "unsaved_btn_save": "Zapisz",
        "unsaved_btn_discard": "Zamknij bez zapisywania",
        "unsaved_btn_cancel": "Anuluj",
        "ext_tip_file": (
            "Otwiera menu Plik z dostępem do otwierania, tworzenia, zapisu, "
            "drukowania, właściwości i przetwarzania PDF."
        ),
        "ext_tip_open": (
            "Otwiera istniejący plik PDF w nowej karcie edytora bez modyfikacji oryginału."
        ),
        "ext_tip_save": (
            "Eksportuje niedestrukcyjną kopię dokumentu wraz ze wszystkimi "
            "komentarzami, pomiarami i pieczątkami."
        ),
        "ext_tip_print": (
            "Otwiera okno drukowania z podglądem na żywo, skalowaniem, "
            "orientacją i trybem skali szarości."
        ),
        "ext_tip_undo": "Cofa ostatnią operację edycji w bieżącej karcie dokumentu.",
        "ext_tip_redo": "Ponawia ostatnio cofniętą operację edycji w bieżącej karcie dokumentu.",
        "ext_tip_theme": (
            "Przełącza motyw wizualny aplikacji między systemowym, jasnym i ciemnym."
        ),
        "ext_tip_lang": (
            "Przełącza język interfejsu na żywo między polskim a angielskim."
        ),
        "ext_tip_shortcuts": (
            "Wyświetla pełną listę skrótów klawiszowych oraz modyfikatorów przyciągania."
        ),
        "ext_tip_select": (
            "Zaznacza, przesuwa, skaluje i obraca obiekty; "
            "przeciągnięcie ramki zaznacza wiele elementów naraz."
        ),
        "ext_tip_pan": (
            "Swobodnie przesuwa widok strony w dowolnym kierunku. "
            "Dostępne zawsze pod środkowym przyciskiem myszy."
        ),
        "ext_tip_copy": (
            "Kopiuje zaznaczone obiekty, aby wkleić je na tej samej lub innej stronie."
        ),
        "ext_tip_paste": (
            "Wkleja skopiowane obiekty lub wstawia obraz bądź tekst ze schowka systemowego."
        ),
        "ext_tip_duplicate": (
            "Tworzy natychmiastowy duplikat zaznaczonych obiektów z niewielkim przesunięciem."
        ),
        "ext_tip_delete": (
            "Usuwa wszystkie zaznaczone odblokowane obiekty (można cofnąć przez Ctrl+Z)."
        ),
        "ext_tip_zoom_in": (
            "Powiększa widok strony. Użyj Ctrl+Kółko myszy, aby płynnie zbliżać pod kursorem."
        ),
        "ext_tip_zoom_out": (
            "Pomniejsza widok strony. Użyj Ctrl+Kółko myszy, aby płynnie oddalać pod kursorem."
        ),
        "ext_tip_zoom_combo": (
            "Wybierz gotowy poziom powiększenia lub wpisz dowolny procent (5%–6400%) "
            "i naciśnij Enter."
        ),
        "ext_tip_zoom_100": "Ustawia powiększenie na rzeczywisty rozmiar 100%.",
        "ext_tip_fit_width": (
            "Dopasowuje powiększenie tak, aby cała szerokość strony mieściła się w oknie."
        ),
        "ext_tip_fit_page": (
            "Dopasowuje powiększenie tak, aby cała strona była widoczna w oknie."
        ),
        "ext_tip_rotate_left": (
            "Obraca bieżącą stronę o 90° w lewo w pamięci "
            "(niedestrukcyjnie, z możliwością cofnięcia)."
        ),
        "ext_tip_rotate_right": (
            "Obraca bieżącą stronę o 90° w prawo w pamięci "
            "(niedestrukcyjnie, z możliwością cofnięcia)."
        ),
        "ext_tip_thumbs": "Pokazuje lub ukrywa dokowalny panel miniatur stron i zakładek.",
        "ext_tip_props": (
            "Pokazuje lub ukrywa panel Właściwości do edycji parametrów "
            "i stylu zaznaczonego obiektu."
        ),
        "ext_tip_objects": (
            "Otwiera filtrowaną listę wszystkich pomiarów, komentarzy, pieczątek "
            "i redakcji w aktywnym dokumencie."
        ),
        "ext_tip_bookmarks": (
            "Otwiera zakładki dokumentu do szybkiej nawigacji i dodawania nowych wpisów."
        ),
        "ext_tip_statusbar": (
            "Pokazuje lub ukrywa dolny pasek statusu ze współrzędnymi, "
            "nawigacją stron i suwakiem powiększenia."
        ),
        "ext_tip_reset_layout": (
            "Przywraca wszystkie panele narzędziowe do ich domyślnego układu dokowania."
        ),
        "ext_tip_grid": (
            "Przełącza siatkę przyciągania (Ctrl) między lokalnym układem obiektu "
            "a globalną siatką strony."
        ),
        "ext_tip_fullscreen": (
            "Rozszerza obszar roboczy na pełny ekran (ponowne F11 przywraca okno)."
        ),
        "ext_tip_native_text": (
            "Zaznacz prostokątem obszar na stronie, aby wykryć tekst PDF, "
            "skopiować go lub zamienić w edytowalny obiekt."
        ),
        "ext_tip_native_objects": (
            "Zaznacz prostokątem wektory, obrazy lub adnotacje PDF, "
            "aby wykryć je i sklonować jako edytowalne obiekty."
        ),
        "ext_tip_text": (
            "Kliknij lub przeciągnij, aby wstawić pole tekstowe z bogatym formatowaniem, "
            "tłem i kształtem ramki."
        ),
        "ext_tip_typewriter": (
            "Wstawia czysty tekst bez ramki i tła bezpośrednio na stronie PDF."
        ),
        "ext_tip_callout": (
            "Wstawia opis w ramce połączony strzałką wskazującą na wybrany szczegół rysunku."
        ),
        "ext_tip_note": (
            "Umieszcza na stronie ikonę notatki z treścią komentarza do przeglądu."
        ),
        "ext_tip_highlight": (
            "Przeciągnij po tekście lub rysunku, aby nałożyć półprzezroczyste zakreślenie "
            "z przyciąganiem do tekstu."
        ),
        "ext_tip_underline": "Dodaje podkreślenie pod tekstem lub istotnymi elementami na stronie.",
        "ext_tip_strikethrough": "Przekreśla nieaktualny tekst lub elementy na stronie.",
        "ext_tip_line": (
            "Rysuje prostą linię wektorową z końcówkami, odczytem długości w skali "
            "oraz opcjonalnym obracanym komentarzem."
        ),
        "ext_tip_arrow": (
            "Rysuje strzałkę kierunkową z konfigurowalnymi grotami i opcjonalną etykietą."
        ),
        "ext_tip_polyline_shape": (
            "Klikaj kolejne wierzchołki, aby narysować otwartą łamaną; "
            "dwuklik lub Enter kończy rysowanie."
        ),
        "ext_tip_polygon_free": (
            "Klikaj wierzchołki, aby narysować dowolny zamknięty wielokąt; "
            "dwuklik lub Enter domyka figurę."
        ),
        "ext_tip_cloud": (
            "Rysuje chmurkę rewizyjną do wyróżniania zmian na rysunkach technicznych."
        ),
        "ext_tip_shapes": (
            "Wybierz gotowy kształt geometryczny: prostokąt, kwadrat, elipsę, "
            "koło lub wielokąt foremny."
        ),
        "ext_tip_custom_shapes": (
            "Wstawia zapisane własne kształty wektorowe lub zapisuje zaznaczony obiekt "
            "w bibliotece."
        ),
        "ext_tip_shape_dim": (
            "Wstawia figurę o dokładnych wymiarach rzeczywistych "
            "przeliczonych z aktywnej skali rysunku."
        ),
        "ext_tip_pencil": (
            "Rysuje odręczne kreski ołówkiem na wektorowej warstwie szkicu."
        ),
        "ext_tip_pen": (
            "Rysuje gładkie linie tuszem idealne do podpisów i szybkich poprawek."
        ),
        "ext_tip_fineliner": (
            "Rysuje cienkie, równomierne linie techniczne do precyzyjnych dopisków."
        ),
        "ext_tip_brush": (
            "Maluje miękkie pociągnięcia pędzlem z regulacją grubości i krycia."
        ),
        "ext_tip_crayon": "Rysuje wyraziste, fakturowane kreski kredką.",
        "ext_tip_watercolor": (
            "Maluje półprzezroczyste pociągnięcia akwarelą o miękkim kryciu."
        ),
        "ext_tip_marker": "Rysuje szerokie linie zakreślającym mazakiem.",
        "ext_tip_spray": "Nanosi rozproszony efekt aerografu wzdłuż toru kursora.",
        "ext_tip_eraser": (
            "Wymazuje odręczne pociągnięcia rysunku bez naruszania treści PDF "
            "ani obiektów wektorowych."
        ),
        "ext_tip_dual_color": (
            "Kliknij nieaktywny kwadrat, aby natychmiast przełączyć kolor, "
            "lub aktywny, aby wybrać nowy."
        ),
        "ext_tip_recent_colors": (
            "Kliknij dowolną z 4 próbek ostatnich kolorów, aby od razu ustawić ją "
            "jako aktywny kolor rysowania."
        ),
        "ext_tip_brush_size": (
            "Ustawia grubość kreski w pikselach dla wybranego narzędzia rysowania."
        ),
        "ext_tip_brush_opacity": (
            "Ustawia poziom krycia (5%–100%) dla wybranego narzędzia rysowania."
        ),
        "ext_tip_stamp": (
            "Kliknij, aby wstawić aktywną pieczątkę, lub rozwiń strzałkę obok, "
            "aby wybrać szablon, własny stempel albo Menedżer stempli."
        ),
        "ext_tip_redact": (
            "Zaznacza obszar redakcji, który trwale usuwa treść pod spodem podczas eksportu."
        ),
        "ext_tip_flatten_item": (
            "Trwale wtapia wyłącznie zaznaczony pomiar, pieczątkę lub komentarz "
            "w warstwę strony (można cofnąć przed zapisem)."
        ),
        "ext_tip_calibrate": (
            "Wskaż dwa punkty o znanej długości na rysunku, "
            "aby automatycznie skalibrować skalę pliku."
        ),
        "ext_tip_distance": (
            "Mierzy odległość w linii prostej między dwoma punktami "
            "(Ctrl przyciąga kąty, Shift krawędzie)."
        ),
        "ext_tip_polyline": (
            "Mierzy łączną długość wzdłuż wielu połączonych odcinków; dwuklik kończy pomiar."
        ),
        "ext_tip_area": (
            "Mierzy pole powierzchni i obwód wielokąta w rzeczywistych jednostkach; "
            "dwuklik zamyka obszar."
        ),
        "ext_tip_angle": (
            "Wskaż trzy punkty (ramię 1, wierzchołek, ramię 2), aby zmierzyć kąt w stopniach."
        ),
        "ext_tip_scale_combo": (
            "Wybiera standardową skalę rysunku (od 1:1 do 1:500) "
            "stosowaną do pomiarów powiązanych ze skalą pliku."
        ),
        "ext_tip_unit_combo": (
            "Wybiera jednostkę wyświetlania (m, cm, mm) dla pomiarów i długości linii."
        ),
        "ext_tip_new_tab": "Otwiera kolejny plik PDF w osobnej, niezależnej karcie dokumentu.",
        "ext_tip_first_page": "Przechodzi bezpośrednio na pierwszą stronę aktywnego dokumentu.",
        "ext_tip_prev_page": "Przechodzi do poprzedniej strony aktywnego dokumentu.",
        "ext_tip_page_spin": (
            "Wpisz numer strony lub użyj strzałek, aby przejść do wybranej strony."
        ),
        "ext_tip_next_page": "Przechodzi do następnej strony aktywnego dokumentu.",
        "ext_tip_last_page": "Przechodzi bezpośrednio na ostatnią stronę aktywnego dokumentu.",
        "ext_tip_zoom_slider": (
            "Przeciągnij suwak logarytmiczny, aby płynnie zmieniać powiększenie od 10% do 6400%."
        ),
        "ext_tip_cursor_coords": (
            "Aktualna pozycja kursora na stronie PDF w milimetrach od lewego górnego narożnika."
        ),
        "ext_tip_doc_info": (
            "Nazwa aktywnego pliku, fizyczny format strony w milimetrach "
            "oraz aktywna skala rysunku."
        ),
        "ext_tip_bs_back": (
            "Zamyka menu Plik i wraca do obszaru roboczego edytora (Esc)."
        ),
        "ext_tip_bs_open": (
            "Pozwala otworzyć plik PDF z dysku lub wybrać jeden z ostatnio używanych dokumentów."
        ),
        "ext_tip_bs_save": (
            "Zapisuje niedestrukcyjną kopię bieżącego dokumentu bez nadpisywania pliku źródłowego."
        ),
        "ext_tip_bs_save_as": (
            "Pozwala wybrać nową nazwę i folder do zapisu kopii aktywnego pliku PDF."
        ),
        "ext_tip_bs_print": (
            "Uruchamia podgląd i drukowanie wszystkich lub wybranych stron bieżącego dokumentu."
        ),
        "ext_tip_bs_proc_cur": (
            "Przekazuje bieżący dokument (wraz z niezapisanymi zmianami) "
            "bezpośrednio do narzędzi przetwarzania PDF."
        ),
        "ext_tip_bs_new": (
            "Tworzy nowy pusty wielostronicowy dokument PDF "
            "w standardowych formatach (A4–A0, Letter)."
        ),
        "ext_tip_bs_proc": (
            "Otwiera studio narzędzi wsadowych: kompresję, konwersję, zarządzanie stronami, "
            "podział/łączenie, obrót i znaki wodne."
        ),
        "ext_tip_bs_props": (
            "Wyświetla ścieżkę pliku, rozmiar, wymiary strony, skalę, metadane "
            "oraz liczbę obiektów w dokumencie."
        ),
        "ext_tip_bs_close": (
            "Zamyka bieżącą kartę dokumentu (pyta o zapis w razie niezapisanych zmian)."
        ),
        "ext_tip_bs_close_all": (
            "Zamyka wszystkie otwarte karty dokumentów (pyta o zapis w razie niezapisanych zmian)."
        ),
        "ext_tip_bs_prefs": (
            "Pozwala zmienić motyw, język, siatkę przyciągania, tryb wykrywania obiektów PDF "
            "oraz skróty."
        ),
    },
}


def tr(key: str, lang: str = DEFAULT_LANGUAGE) -> str:
    """Return the localized string for ``key`` in ``lang`` (falling back to EN, then ``key``)."""
    lang_dict = TRANSLATIONS.get(lang) or TRANSLATIONS.get("en", {})
    if key in lang_dict:
        return lang_dict[key]
    en_dict = TRANSLATIONS.get("en", {})
    return en_dict.get(key, key)

# Faults seen before, and what stops them now

Every fault found in the builds, the test campaigns and the work of two people on one module, with the test that shows it is caught. 222 faults: 141 are
stopped by code, 50 partly, and 31 are only mentioned to the agents or not looked for at all.

**When a new fault is found:** write a check in code that would have caught it, in any module and not only in the one where it was seen, and a test that fails
without the check. Try the check on finished modules too: one that blames good work costs a paid repair. Then add a line here. A sentence in a skill is only for
what code cannot judge, and such a fault belongs in the last two lists.

"Stopped" means that the platform repairs it, asks about it, or lists it as open before the module is handed over. It does not mean that an agent never makes the mistake again.

## Stopped by code

### Science and what the plots show

- A fix for the look changed what a plot computes, for example another reference line or 0.6 added to every bar. (`test_judged_by_code.test_every_button_of_a_tab_is_pressed`)
- Training failed because the code asked for a column that the data loader had dropped, and only a status text said so. (`test_what_is_drawn.test_a_mistake_that_only_a_status_text_tells`, `test_what_is_drawn.test_a_mistake_written_after_the_except_block`)
- The module was promised an accuracy it cannot reach, so the build could never pass. (`test_meaningful_tests.test_the_tester_corrects_the_limit_before_any_repair`, `test_criterion.test_unreachable_threshold_asks_then_accept_finishes_the_build`)
- A tab opened with empty plots and only filled when the student found and pressed the right button. (`test_data_presentation.test_an_empty_tab_and_tiny_dots_are_found_and_a_good_tab_is_not`)
- A plot showed only its axes or legend after opening or after its button was pressed, so the student saw no result. (`test_what_is_drawn.test_a_plot_that_stays_empty`, `test_what_is_drawn.test_what_waits_for_the_learner_is_a_question`)
- Parts of a plot were missing without any error: two of three reaction orders were not drawn. (`test_build.test_what_bokeh_itself_cannot_draw_fails_the_build_check`)
- A plot stayed empty or incomplete because its data columns had different lengths. (`test_self_healing.test_uneven_plot_columns_fail_the_checks`)
- On a log axis a line was not drawn, or bars and error bars that reach zero vanished. (`test_what_is_drawn.test_a_series_that_vanished_beside_others`, `test_what_is_drawn.test_a_series_without_a_result_yet_or_shown_later_is_quiet`)
- Points coloured by category were not drawn at all. (`test_what_is_drawn.test_a_series_that_vanished_beside_others`)
- The app was squeezed (480 of 1280 px, plots 55 to 160 px wide), stood off centre, or left a third of a large screen empty. (`test_self_healing.test_layout_pushed_to_one_side_or_squeezed_is_reported_by_code`, `test_self_healing.test_a_layout_fault_that_shows_on_another_screen_only_is_reported_once`)
- Plots ran past the right edge, so the legend and the end of the curves were cut off. (`test_checks_fixes.test_a_wide_text_in_one_tab_leaves_the_others_on_the_page`, `test_checks_fixes.test_the_box_that_is_too_wide_is_named`)
- Ten tab titles in one row were wider than the screen and pushed the whole module out. (`test_parts.test_a_long_row_of_tab_titles_wraps`)
- The app appeared in the wrong place on the page. (`test_build.test_app_embedded_in_head_fails_the_build_check`)
- The control column was too narrow and the right end of every control was cut off. (`test_self_healing.test_a_layout_fault_that_shows_on_another_screen_only_is_reported_once`, `test_module_folders.test_sliders_count_as_content_when_centering_is_measured`)
- The legend box covered the curves or points the student should read. (`test_data_presentation.test_a_legend_the_tab_puts_in_a_corner_goes_above_too`, `test_what_is_drawn.test_covered_points_cut_texts_and_an_empty_main_plot`)
- Formulas were shown as raw typed text or ran together, and prices with dollar signs turned into formulas. (`test_what_is_drawn.test_a_formula_shown_as_typed`)
- Numbers and ticks were badly formatted, such as 0.00009848089381, 12708.0 rows, or fractional ticks on a count. (`test_what_is_drawn.test_a_table_that_is_hard_to_read`)
- Tables showed a double '#' column, '(null)' labels, or only headers with no rows. (`test_what_is_drawn.test_a_table_that_is_hard_to_read`)
- Data points were too small to see. (`test_data_presentation.test_an_empty_tab_and_tiny_dots_are_found_and_a_good_tab_is_not`, `test_data_presentation.test_dots_are_large_when_few_and_follow_their_source`)
- Tabs stood in alphabetical order instead of the lesson's order. (`test_parts.test_a_tab_without_its_place_follows_the_plan`)
- New pages and sections of text were never reachable: none of seven new pages was in the menu. (`test_parts.test_a_module_that_lists_its_sections_gets_the_new_one_in_the_list`, `test_parts.test_the_app_finds_its_tabs_and_sections_in_order`)
- The whole page lost its menu after a change. (`test_parts.test_a_rewritten_page_keeps_its_menu`)
- A request in another language gave a plan or a module in that language instead of English. (`test_static_pass.test_it_is_sent_back_once`, `test_static_pass.test_a_page_in_another_language_is_sent_back_once_and_then_named`)
- Empty plots and flat lines behind buttons passed the visual review. (`test_checks_fixes.test_more_than_four_are_pressed_and_skipped_ones_take_no_place`)
- The Designer approved a picture of another tab; the new tab was never looked at. (`test_module_folders.test_the_capture_opens_the_first_listed_tab_too`)
- Two rounds were spent on the text of the browser's own file button, which no module can change. (`test_module_folders.test_the_browsers_own_file_input_text_is_not_an_issue`)
- A false alarm about 344 px of empty space cost a repair and left a good module as 'needs repair'. (`test_module_folders.test_sliders_count_as_content_when_centering_is_measured`)
- The build was delivered with display faults the review had already named. (`test_judged_by_code.test_one_thing_that_cannot_be_mended_does_not_keep_the_others`)
- Two formulas stood right after each other and read as one. (`test_what_is_drawn.test_two_formulas_that_run_together`)
- A setting was changed, the old result stayed on the page, and nothing said that it only counts after the button is pressed. (`test_data_presentation.test_a_setting_that_waits_for_the_button_says_so`)
- A running average began and ended far too low, because it counted zeros beside the data. (`test_static_pass.test_a_running_average_that_counts_zeros_beside_the_data`)
- The colours of a table of counts were set for numbers from 0 to 1, so 16 and 1778 people had one colour. (`test_what_is_drawn.test_a_colour_scale_that_does_not_reach_the_numbers`)
- One of two classes was grey, because the data said 1 and the colours +1. (`test_what_is_drawn.test_a_category_written_in_two_ways_is_grey`)
- The boundary and the margins of a support vector machine were never drawn: the code gave a line lists instead of numbers, Bokeh said nothing, and 41 tests passed. (`test_what_is_drawn.test_a_line_whose_places_are_lists_is_not_drawn`)
- Three plots stood in one row beside the controls, 294 px wide each, and the Builder could not mend it from the tab. (`test_data_presentation.test_at_most_two_plots_stand_beside_each_other`)
- One plot without an axis title kept the Project Manager from comparing the work with the request, and a missing part was not named. (`test_hard_to_read.test_the_manager_still_compares_the_work_with_the_request`)

### Code, tests and speed

- The whole app was blank in the browser although every test passed ('invalid color array', a label placed at a category name, an image that is not a 2D array). (`test_build.test_a_label_placed_at_a_name_fails_the_build_check`, `test_build.test_what_bokeh_itself_cannot_draw_fails_the_build_check`)
- The first Gaussian process module was reported as built but was blank in the browser. (`test_module_folders.test_an_app_that_does_not_draw_is_fixed_and_looked_at_again`, `test_module_folders.test_missing_app_is_found_by_code_and_a_failing_fix_is_undone`)
- A fix for the look left the module blank, without some tabs, or had fixed nothing, and was accepted. (`test_module_folders.test_a_fix_that_stops_the_app_drawing_is_undone`, `test_module_folders.test_a_fix_that_breaks_the_app_is_repaired_before_it_is_undone`)
- The app broke after a feature was added ('TabPanel.child: expected UIElement, got tuple'). (`test_feature_context.test_callers_of_a_changed_tab_include_the_entry`, `test_projects.test_a_feature_that_does_not_open_restores_the_module`)
- Predict crashed after pressing Train, while every test passed. (`test_checks_fixes.test_a_tab_that_breaks_after_another_tabs_button_is_found`)
- A feature removed or replaced controls that nobody asked to remove. (`test_loose_ends.test_a_button_a_feature_dropped_comes_back_or_is_named`, `test_loose_ends.test_a_button_the_user_wanted_gone_is_not_put_back`)
- A tab with an upload failed at once with 'FileInput.value doesn't have a value set', and eight repair rounds guessed at it. (`test_self_healing.test_an_error_a_handler_hides_in_its_status_reaches_the_test_output`)
- The app or its first tests failed because the code used Bokeh names and settings that do not exist. (`test_static_pass.test_names_and_keywords_bokeh_does_not_have`, `test_static_pass.test_select_with_a_class_and_select_as_a_list`)
- Tabs crashed on opening because a colour name does not exist in the shared colour table. (`test_design_kit_versions.test_any_name_has_a_colour_and_keeps_it`)
- Tabs failed on ImportError although the Builder had written the needed name, and it repaired the same thing for nine rounds. (`test_parts.test_the_kit_is_nobodys_to_change`, `test_parts.test_a_new_module_gets_the_kit_and_not_the_builders_stand_in`)
- The tests could not start because a file imports a name that another file of the module does not define. (`test_static_pass.test_a_name_another_file_does_not_define_is_found_with_what_it_has`, `test_static_pass.test_only_the_file_is_asked_for_again_and_the_others_are_kept`)
- A delivered Python file could not be read by Python. (`test_checks_fixes.test_they_are_sent_back_with_the_line`, `test_delivery.test_a_file_python_cannot_read_never_costs_the_others`)
- The module took 40 seconds to open, while every test passed. (`test_checks_fixes.test_a_page_or_a_slider_that_computes_for_long_is_named`, `test_checks_fixes.test_one_that_the_preview_would_give_up_on_fails_the_checks`)
- The page froze on each slider move. (`test_checks_fixes.test_a_page_or_a_slider_that_computes_for_long_is_named`)
- A module's page stayed blank for minutes when started from its own start file. (`test_module_folders.test_the_start_script_does_not_build_the_app_to_see_whether_it_is_there`)
- A module that needed more than two seconds to draw could not be opened in the preview. (`test_checks_fixes.test_an_app_that_needs_more_than_two_seconds_can_be_opened`)
- On some Macs a module's page or preview needed 10 to more than 30 seconds to start. (`test_preview.test_a_slow_name_service_does_not_hold_up_the_page`, `test_module_folders.test_the_start_script_does_not_build_the_app_to_see_whether_it_is_there`)
- Repairs worked blind or fixed one failure per round, because the failure report cut off or hid the other failures, the real error, the line or the slow test's name. (`test_self_healing.test_every_failure_is_listed_before_the_tail`, `test_checks_fixes.test_one_failure_on_a_long_text_keeps_the_test_the_line_and_what_was_expected`)
- Tests saw only 'unexpectedly None', and every repair guessed at the cause. (`test_self_healing.test_an_error_a_handler_hides_in_its_status_reaches_the_test_output`, `test_self_healing.test_an_error_shown_among_passing_tests_reaches_the_repair`)
- Passing or failing tests were not recognised, so questions were not asked and cases counted as having no test. (`test_checks_fixes.test_a_progress_counter_does_not_hide_a_passing_test`, `test_checks_fixes.test_every_kind_of_result`)
- A failing test was made to pass by weakening it: another seed, a looser limit, a check moved, dropped or skipped, so 'passed' did not mean 'fixed'. (`test_referee.test_every_way_to_check_less_is_seen`, `test_referee.test_deleting_or_skipping_the_failing_test_does_not_pass`)
- The right correction of a wrong test was refused again and again, so a correct module could not pass. (`test_judged_by_code.test_anything_else_stays_refused`)
- One refused test edit threw away the rest of a good repair. (`test_self_healing.test_a_refused_test_edit_does_not_throw_away_the_rest_of_the_repair`, `test_self_healing.test_only_what_was_ruled_on_stays_of_a_partly_refused_repair`)
- The first builds failed because the tests used a test package that is not installed. (`test_static_pass.test_a_package_that_is_not_installed`)
- An old test already failed before the work began and was carried from change to change. (`test_delivery.test_a_check_that_failed_before_the_change_is_not_blamed_on_it`)
- Many planned test cases had no test, or none named after them, so nobody could see what was checked. (`test_meaningful_tests.test_the_tests_that_are_missing_are_asked_for_once_and_the_rest_is_kept`, `test_meaningful_tests.test_a_case_the_tester_cannot_show_is_open_and_gets_its_test`)
- The test plan was rejected because a case was labelled with the wrong criterion or a criterion had no case. (`test_planning_fixes.test_every_step_with_a_fault_that_stays_still_ends_in_a_plan_that_builds`, `test_skills_and_artifacts.test_test_plan_needs_coverage_edge_case_and_oracle`)
- The user was not asked about an unreachable threshold, although a question for this case exists. (`test_criterion.test_unreachable_threshold_asks_then_accept_finishes_the_build`, `test_failing_first.test_no_question_about_a_threshold_when_a_repair_broke_another_test`)
- A criterion question could be asked while other tests were still crashing, and a widget's position (children[0]) was counted as a criterion's number. (`test_self_healing.test_no_criterion_question_while_other_tests_crash`, `test_self_healing.test_finding_a_widget_another_way_is_not_a_weaker_test`)
- The user was asked, or would have been asked, to lower a goal that can be reached. (`test_criterion.test_a_second_opinion_that_disagrees_goes_to_the_builder_not_the_developer`, `test_criterion.test_invented_measurement_is_rejected`)
- The same test failed three times because each repair saw and edited only the test, never the code it exercises. (`test_feature_context.test_repair_context_for_an_assertion_failure_shows_the_tab_code`, `test_feature_context.test_a_failing_test_brings_the_code_it_exercises`)
- A finished build that worked ended as 'blocked'. (`test_judged_by_code.test_blocked_over_tests_that_passed_is_not_handed_over`)
- The Tester said 'needs repair' or 'not run' although the test had passed. (`test_judged_by_code.test_the_tests_named_after_a_case_decide`)
- More than half of the repair time went into running all tests to see the same one fail. (`test_failing_first.test_the_whole_suite_waits_for_the_failing_test`, `test_failing_first.test_a_repair_that_breaks_another_test_does_not_pass`)
- Rulings on changed tests took up to half of a feature's cost. (`test_referee.test_a_change_found_fair_is_not_ruled_on_again`, `test_referee.test_an_honest_repair_costs_no_ruling`)
- On a computer busy with something else, a module that opens in 6 s was called too slow. (`test_checks_fixes.test_a_busy_computer_gets_more_time`)
- A colour that the theme gives to any name was called missing, and four good files were sent back. (`test_loose_ends.test_a_dictionary_that_makes_what_it_does_not_have`)
- A test named after one case counted for another case with the same number, so the wrong criterion was blamed. (`test_hard_to_read.test_a_test_with_a_whole_id_belongs_to_that_case_only`)

### The process, the team and their computers

- A complete design was rejected twice with 'tab train has no file ... (none)', and the build stopped. (`test_rejected_corpus.test_sindy_design_with_folder_prefix_passes_after_normalization`, `test_rejected_corpus.test_other_nesting_gets_a_message_that_says_what_to_write`)
- A project holding only the student's data file was treated as a finished module, and the build was refused. (`test_build_ends.test_what_a_person_brought_is_never_written_over`, `test_build_ends.test_a_folder_with_an_app_is_still_a_module`)
- A dataset the student brought stopped the build, was asked for again, or was written over. (`test_build_ends.test_what_a_person_brought_is_never_written_over`, `test_build_ends.test_later_a_change_may_add_to_it_and_change_it_when_it_is_named`)
- The build stopped because a planned file was not written, although all other files were good. (`test_build_ends.test_a_file_that_is_never_written_is_an_open_point_and_no_dead_end`, `test_build_ends.test_written_in_the_finishing_step_nothing_is_open`)
- The Builder's file set was rejected again and again for a missing file, a different one each time. (`test_build.test_a_missing_designed_file_is_asked_for_alone_and_merged`)
- The module left out what the person wanted: a rebuilt SINDy had about a third of the original's scope, and chosen features were not followed to the end. (`test_guided_setup.test_thin_prompt_goes_through_two_rounds_to_a_plan_that_has_every_chosen_feature`, `test_guided_setup.test_code_writes_the_criterion_when_it_is_still_missing`)
- Two change requests in a row failed after two repairs each and were undone, so the user paid and got no change. (`test_self_healing.test_failing_tests_are_diagnosed_and_repaired_again_until_they_pass`, `test_build.test_revision_that_no_longer_opens_is_rolled_back`)
- A failed build or feature was put back to the old version and ended with only 'Try again', with no reason and nothing left to look at. (`test_module_folders.test_a_failed_feature_is_diagnosed_and_continued_from_its_attempt`, `test_recovery.test_no_failure_card_sends_the_developer_to_retry_or_start_over`)
- The library showed 'Ready' for a module whose last build had failed some of its tests. (`test_build_ends.test_ready_is_only_said_of_what_is_in_the_module`, `test_build_ends.test_what_a_hand_edit_or_a_later_feature_does_to_it`)
- A run cut off by closing the platform or by the spending limit ended in an error or looked busy for ever, with no way on. (`test_stopped_runs.test_a_feature_stopped_in_a_repair_is_handed_over_and_can_be_fixed_or_undone`)
- A long answer was cut off at the output limit and all its good files were lost (28 of 29 in one build). (`test_self_healing.test_a_build_cut_off_at_the_output_limit_keeps_its_complete_files_and_asks_for_the_rest`, `test_self_healing.test_complete_files_are_salvaged_from_a_cut_off_answer`)
- A good answer from an agent was thrown away because of a small slip in its JSON format. (`test_flow_checks.test_small_slips_in_json_are_read`, `test_flow_checks.test_the_files_of_an_unreadable_answer_are_kept`)
- A passing build was lost because the final report could not be written. (`test_self_healing.test_a_qa_report_that_will_not_validate_does_not_cost_a_passing_build`, `test_stopped_runs.test_a_budget_spent_at_the_testers_report_does_not_cost_the_passing_build`)
- A finished build was handed over as 'needs repair' or 'blocked' although its automatic checks passed. (`test_build_ends.test_what_the_designer_noted_is_not_reported_again`)
- The closing message said 'checks passed' and 'needs repair' at the same time. (`test_feature_context.test_checks_without_a_test_are_not_called_a_repair`)
- The agents repeated the same wrong repair for many rounds, so a small change cost many times the usual ($2.46 against about $0.33). (`test_self_healing.test_the_same_failure_again_and_again_stops_after_two_self_fixes`, `test_self_healing.test_a_new_cause_for_the_same_failure_earns_another_round`)
- The Builder went in circles for five rounds on the same four failures. (`test_self_healing.test_what_the_first_rounds_could_not_fix_is_a_hard_repair`, `test_anthropic_provider.test_repairs_can_use_their_own_model_and_effort`)
- The Builder's answer for a whole module was rejected twice and only a fresh try built it. (`test_build.test_a_cut_off_builder_answer_is_retried_on_its_own`)
- The platform's own fixed rules sent back good plans, even for things the student had asked for. (`test_flow_checks.test_an_unusual_page_is_accepted_at_once_with_a_remark`)
- A change was delivered as passed, with only a note that some parts are not connected and do not work. (`test_build_ends.test_a_part_that_is_not_connected_can_be_sent_back`, `test_build_ends.test_what_the_manager_still_misses_is_an_open_point`)
- The module lost its connection during the browser check, and the Builder was sent to repair a module that was fine. (`test_flow_checks.test_a_server_lost_twice_is_no_fault_of_the_module`)
- The browser check held a build up for minutes: 45 s for each pressed button, or five minutes with all pictures already made. (`test_browser_close.test_the_result_does_not_wait_for_it`, `test_browser_close.test_the_time_limit_holds_while_a_helper_keeps_the_streams_open`)
- Every try was refused because the request was about 1.5 million tokens long. (`test_build.test_a_data_file_shows_only_how_it_begins`, `test_anthropic_provider.test_a_request_that_is_too_long_is_shortened_once`)
- A request sent right after a run ended was refused. (no test of its own)
- Undoing a feature took back only part of it. (`test_module_folders.test_a_feature_still_goes_back_whole_after_a_visual_fix`, `test_stopped_runs.test_the_next_change_never_overwrites_the_copy_of_the_good_version`)
- Full view closed as soon as 'Choose file' was pressed. (no test of its own)
- One module was shown under another's name, or opening one joined the start of another. (`test_preview.test_overlapping_starts_do_not_kill_each_other`)
- After the last module was deleted, 'Needs you 0' stayed in the left column. (no test of its own)
- Nobody could send a useful report of a fault. (`test_diagnostics.test_a_failed_run_is_explained_in_one_file`, `test_diagnostics.test_secrets_are_removed_and_ordinary_text_is_not`)
- Several people's features clashed in the same lines when they were combined. (`test_parts.test_two_people_add_a_tab_at_once_and_git_merges_both`, `test_resolve.test_two_additions_in_one_place_need_no_agent`)
- Two platform servers built the same project at the same time. (`test_module_folders.test_a_second_platform_process_cannot_build_the_same_module`, `test_stopped_runs.test_a_reused_process_id_does_not_fool_the_check`)
- The student's build used old rules, because the platform was updated on disk but not restarted. (`test_flow_checks.test_an_update_on_disk_is_told_until_the_restart`)
- A fresh copy of the platform had no ODE fits, no classifiers and no browser check, without a word. (`test_setup.test_every_requirement_is_pinned_in_the_lock`, `test_setup.test_startup_says_what_is_missing`)
- There was no simple way to start the platform on a new computer. (`test_run_script.test_the_first_python_that_is_new_enough_starts_the_platform`)
- On a friend's Windows 11 every run stopped at the first call: 'Application Control policy has blocked this file'. (`test_blocked_files.test_claude_answers_when_windows_blocks_jiter`, `test_blocked_files.test_what_has_no_way_round_is_named_before_a_run`)
- The platform's own tests failed on Windows and Linux while they passed on the Mac, and nobody could see why. (no test of its own)
- The user's own numbers were changed or, the other way round, the platform's estimates were treated as the user's demands. (`test_planning_fixes.test_only_numbers_found_in_the_persons_words_bind`)
- What the user answered to a question did not reach the later agents. (`test_planning_fixes.test_every_later_step_sees_the_question_with_its_answer`)
- A plan was made before a teammate's changes arrived and did not fit the module any more. (`test_team_safety.test_a_plan_made_before_a_pull_is_reported_on_approval_without_blocking`)
- A teammate's pulled changes or a person's own edit could be overwritten by an agent, an undo or a save. (`test_team_safety.test_a_file_pulled_while_the_builder_writes_is_shown_to_it_before_it_is_replaced`, `test_team_safety.test_rollback_leaves_a_file_someone_changed_after_the_platform_wrote_it`)
- Two parts that each worked alone failed once both were merged, and nobody was told. (`test_team_fixes.test_get_latest_says_which_checks_fail_and_offers_a_change`)
- A member could not share, and paid twice for a combination that was then refused, because of a failing test that was not theirs. (`test_team_fixes.test_sharing_is_refused_only_for_what_the_team_does_not_have`, `test_team_fixes.test_the_model_is_not_paid_twice_for_the_teams_own_failure`)
- Combining two people's parts ended in a dead end. (`test_resolve.test_a_test_that_says_mine_is_the_last_is_corrected`, `test_team_fixes.test_a_failure_the_combination_made_is_tried_again_and_then_left_for_the_builder`)
- After "Create pull request" on GitHub's page the console went on asking for it, on computers without GitHub's command line tool. (`test_team.test_a_pull_request_opened_on_githubs_page_is_noticed`)
- After Combine, the teammates' own commits were counted as changes the user still had to share. (`test_team.test_a_teammates_work_brought_into_a_branch_is_not_counted_as_own`)
- GitHub refused a send, and the user did not learn why or whether the work was safe. (`test_team.test_a_send_github_refused_is_saved_and_goes_out_later_with_its_own_text`)
- Whole files looked changed between Windows and other computers. (`test_team_conflicts.test_line_endings_do_not_make_a_file_changed`, `test_run_script.test_windows_line_endings_only_where_windows_reads_them`)
- Installation failed because the Python version had no built packages, or the pinned versions did not fit. (`test_run.test_a_python_too_new_for_the_packages_is_not_used`, `test_run.test_an_old_python_gets_a_plain_message_and_the_name_of_a_newer_one`)
- Names, paths or text with other letters broke the platform or a module's process on some computers. (`test_clone_anywhere.test_names_work_on_every_system`, `test_clone_anywhere.test_a_project_with_accented_letters_previews_and_downloads`)
- The browser check found no browser on other computers. (`test_clone_anywhere.test_windows_finds_chrome_then_edge`, `test_clone_anywhere.test_linux_finds_chromium_on_the_path`)
- Team buttons failed because git, a name or a GitHub sign-in was missing; GitHub Desktop was wrongly said to be enough. (`test_readiness.test_without_git_modules_can_be_built_and_the_team_part_says_how`, `test_readiness.test_a_name_and_a_sign_in_are_asked_for_before_the_first_pull_request`)
- The start file on Windows started the platform a second time after Ctrl+C or an error, and a taken port was not explained. (`test_run_script.test_the_platform_is_started_once_whatever_it_ends_with`, `test_clone_anywhere.test_a_taken_port_stops_the_start_and_names_the_setting`)
- The console stayed on 'working' although the run had stopped or the platform had been closed. (`test_console_fixes.test_a_run_the_platform_was_closed_on_offers_to_keep_going`, `test_console_fixes.test_an_event_the_page_does_not_know_never_leaves_it_working`)
- A message was treated as another kind of request than the user meant, and after a stop nothing could be written. (`test_console_fixes.test_a_message_to_a_stopped_run_is_a_hint_to_keep_going_with`, `test_console_fixes.test_change_this_module_is_sent_as_a_direct_change`)
- Retrying an old run stopped with an internal message ('cannot transition from qa to architecture'). (`test_build.test_a_run_made_before_a_step_existed_is_not_retried_at_that_step`)
- The first request could not be stopped, or the page did not say that it was stopping. (`test_stop.test_a_plan_is_stopped_and_goes_on_later`, `test_stop.test_a_stopped_change_leaves_the_module_as_it_was`)
- Taking the screenshots took longer than seven minutes, so nobody looked at the page. (`test_flow_checks.test_finished_pictures_are_used_when_the_time_is_over`, `test_flow_checks.test_tabs_beyond_the_limit_are_named_and_others_are_not`)
- The build stopped because the spending limit was reached or the model's vendor refused the request. (`test_flow_checks.test_too_little_money_is_told_before_a_build_starts`)
- A comparison passed its test only because the Builder gave the two runs different start values; it asked the user to decide, and nobody showed the user that question. (`test_hard_to_read.test_what_the_builder_asks_the_person_to_decide_reaches_the_person`)
- On Windows other line endings made git call a whole file a conflict, although the two people had changed different places. (`test_team_conflicts.test_other_line_endings_are_no_conflict`)
- The closing message named something as missing that a later fix for the look had already added. (`test_hard_to_read.test_what_a_fix_for_the_look_added_is_no_longer_missing`)
- At every press of Fix these the Project Manager saw only what that press had changed, asked again for what the build had written, and the user paid for it. (`test_hard_to_read.test_a_press_of_fix_these_is_judged_with_all_the_work`)
- What the Designer had seen twice was dropped at the last look, because code had measured another fault, and the module was handed over without a word about it. (`test_hard_to_read.test_what_the_designer_saw_is_not_dropped_for_what_code_measured`)
- An agent's whole plan was thrown away and paid for again because the sentence about it was missing. (`test_build.test_reply_wrapped_in_text_or_with_a_string_artifact_is_read`)
- The Project Manager was shown a shortened text and wrote its sudden end into the plan as a fault of the design. (`test_hard_to_read.test_a_reader_is_told_where_a_text_was_cut`)
- Fix these undid a right repair, because the mended test uncovered faults that had been hidden behind it. (`test_hard_to_read.test_faults_a_failing_test_had_hidden_do_not_undo_its_repair`)
- Undo left files behind that were written after a try had been put back. (`test_hard_to_read.test_undo_also_takes_back_what_followed_a_try_that_was_put_back`)

## Partly stopped

### Science and what the plots show

- A plotted quantity had the right shape but was about 65,000 times too large, and every test still passed. *Still gets through:* The size test may check the calculation instead of the plot; changes asked in chat get no such list. (`test_magnitudes.test_no_answer_never_blocks_and_is_shown_on_the_plan_and_after_the_build`, `test_meaningful_tests.test_a_test_with_another_number_is_named`)
- The calculation itself gave a wrong number, such as a total probability that is not 1 or a path that never lands. *Still gets through:* A plan without an independent number, and a test that takes the expected value from the calculation it judges. (`test_meaningful_tests.test_a_test_with_another_number_is_named`, `test_skills_and_artifacts.test_test_plan_needs_coverage_edge_case_and_oracle`)
- A fitted growth line lay flat under rising data and meant nothing. *Still gets through:* The Designer is asked about it on a first build. A bad fit under an unusual name, and changes asked in chat, are not looked at. (`test_what_is_drawn.test_what_a_learner_cannot_compare_is_a_question`, `test_what_is_drawn.test_lines_that_follow_no_dots_and_colours_that_belong_together_are_no_question`)
- A simulation starting at time 0 was drawn and scored against held-out data that starts at time 21. *Still gets through:* The Designer is asked about it on a first build. Date axes and a small shift are not seen. (`test_what_is_drawn.test_what_a_learner_cannot_compare_is_a_question`, `test_what_is_drawn.test_lines_that_follow_no_dots_and_colours_that_belong_together_are_no_question`)
- The app opened with default settings that do not show the lesson, such as a flat line or a table without rows. *Still gets through:* Defaults that show something, but not the lesson, such as noise 0; after chat changes nobody is asked about flat lines. (`test_what_is_drawn.test_a_table_without_rows`, `test_what_is_drawn.test_flat_lines_are_a_question_for_the_designer`)
- Example data lay on a perfect line, so every residual plot was flat. *Still gets through:* Residuals drawn as bars or histograms, and changes made in chat, where the Designer does not look. (`test_what_is_drawn.test_flat_lines_are_a_question_for_the_designer`)
- The score looked too good because rows of the same catalyst were in both the training and the test data. *Still gets through:* The Researcher is told which column repeats. Code does not stop a random split. (`test_flow_checks.test_the_researcher_is_told_which_rows_belong_together`)
- The plan expected a result that cannot occur, and the repairs kept blaming the test or the code. *Still gets through:* An impossible behaviour without a near number is recognised only if an agent works it out. (`test_meaningful_tests.test_the_tester_corrects_the_limit_before_any_repair`, `test_self_healing.test_a_wrong_plan_may_change_what_a_test_measures_but_not_the_criterions_numbers`)
- A plot that was the core result of a new feature was missing from its tab. *Still gets through:* The Designer is asked when a tab has fewer plots than planned. (`test_what_is_drawn.test_a_tab_with_fewer_plots_than_planned_is_a_question`, `test_what_is_drawn.test_covered_points_cut_texts_and_an_empty_main_plot`)
- Labels, slider titles, table headers or button texts were cut off, and tables did not grow with their rows. *Still gets through:* Dropdown texts, axis titles, plain tables with a fixed height, and all changes made in chat. (`test_what_is_drawn.test_covered_points_cut_texts_and_an_empty_main_plot`, `test_data_presentation.test_a_long_slider_title_stays_in_the_panel`)
- Plots had no axis titles or no units, so the student could not tell what is shown. *Still gets through:* A title without its unit; plots with pictures, cells or pies; apps without tabs. (`test_what_is_drawn.test_axes_without_titles`)
- Names or numbers along an axis were printed over each other and could not be read. *Still gets through:* Changes asked in chat are not looked at. (`test_what_is_drawn.test_covered_points_cut_texts_and_an_empty_main_plot`)
- Things that must be told apart, such as truth and model, had the same or nearly the same colour or marker. *Still gets through:* The Designer is asked. Series without a name in the legend, and colours read from a column, are not seen. (`test_what_is_drawn.test_what_a_learner_cannot_compare_is_a_question`, `test_what_is_drawn.test_lines_that_follow_no_dots_and_colours_that_belong_together_are_no_question`)
- One curve lay exactly on another and hid it, so the student thinks it is missing. *Still gets through:* The Designer is asked. Hidden dots, and curves computed at different x values, are not seen. (`test_what_is_drawn.test_what_a_learner_cannot_compare_is_a_question`, `test_what_is_drawn.test_lines_that_follow_no_dots_and_colours_that_belong_together_are_no_question`)
- The legend named a curve or group that was not drawn, such as 'pinned run' or 'training points (0)'. *Still gets through:* The design kit names only what is drawn. A legend made with plain Bokeh is not checked. (`test_data_presentation.test_the_legend_names_nothing_that_is_not_drawn`)
- One huge value, or a quantity of another size, flattened everything else on the plot. *Still gets through:* The Designer is asked. One extreme value in a line, and bars, are not seen. (`test_what_is_drawn.test_what_a_learner_cannot_compare_is_a_question`, `test_what_is_drawn.test_lines_that_follow_no_dots_and_colours_that_belong_together_are_no_question`)
- The axis range did not fit the data: a measurement was outside the plot, or small differences could not be seen. *Still gets through:* A range much wider than the data, so that small differences cannot be seen; for that there is only an instruction. (`test_what_is_drawn.test_a_fixed_range_that_hides_points`, `test_what_is_drawn.test_a_range_that_is_set_later_or_moved_by_the_learner`)
- The time plot did not cover the whole trajectory. *Still gets through:* A simulation that itself stops too early, and cut curves after a chat change. (`test_data_presentation.test_plots_over_time_have_the_whole_width`, `test_what_is_drawn.test_a_fixed_range_that_hides_points`)
- The predicted-against-measured plots had no y = x line and no axis labels. *Still gets through:* The line is missing in tabs without the standard layout, or when the axis titles use other words. (`test_what_is_drawn.test_axes_without_titles`, `test_data_presentation.test_predicted_against_measured_gets_its_diagonal`)
- The dots of two classes had one colour, so nobody could see what the model separates. *Still gets through:* The Designer is asked about it, and may find it right. (`test_what_is_drawn.test_groups_that_look_alike_are_a_question`)
- The dots were crushed into a corner because a computed line went on ten times beyond them, or a fitted line ended before the last measurements. *Still gets through:* The Designer is asked about it with the default settings only. (`test_what_is_drawn.test_dots_a_line_leaves_no_room_and_a_fit_that_stops_early`)

### Code, tests and speed

- Pressing a button or changing a control raised an error, although the app opened and all tests passed. *Still gets through:* Each control gets one other value, each choice of a short list is tried. Text fields are not; what was not reached is named. (`test_what_controls_do.test_a_button_of_an_app_without_tabs`, `test_what_controls_do.test_what_was_not_tried_is_named`)
- A tab stopped or ignored the uploaded data because it read a shared entry that nobody had stored under that name. *Still gets through:* The module's own file is uploaded. With several files that fit, nothing is; a tab that ignores an upload without an error is not seen. (`test_what_controls_do.test_an_upload_arrives_as_the_browser_sends_it`, `test_what_controls_do.test_the_modules_own_file_as_an_upload`)
- A control or promised action was on the page but did nothing. *Still gets through:* A control whose value is passed on to a function that ignores it, or whose callback changes nothing. (`test_loose_ends.test_a_control_that_is_only_placed_on_the_page_is_found`, `test_static_pass.test_a_control_nothing_reads_is_asked_about_with_the_first_answer`)
- Changing a control in one tab did not change the other tabs that depend on it. *Still gets through:* A setting stored through a variable of its own is not followed, nor a redraw that keeps the old result. (`test_loose_ends.test_a_setting_that_is_stored_and_never_read_is_found`)
- A run with three states could never be simulated, because the page offered start values for only two states. *Still gets through:* A fault that needs two choices set together is not tried. (`test_what_controls_do.test_a_choice_that_fails_only_when_its_button_is_pressed`, `test_what_controls_do.test_a_choice_whose_button_is_in_another_tab_or_beside_the_tabs`)
- Pressing a tab's main button only answered that something must be done first, and nothing was drawn. *Still gets through:* Chat changes, computers without a browser, and tabs showing data whose button alone only asks for another step. (`test_what_is_drawn.test_what_waits_for_the_learner_is_a_question`, `test_data_presentation.test_an_empty_tab_and_tiny_dots_are_found_and_a_good_tab_is_not`)
- The test suite ran out of time again and again, and repairing tests around heavy training was slow. *Still gets through:* The repair is told to compute a result once and share it. (`test_judged_by_code.test_a_suite_that_takes_long_names_its_own_slow_tests_once`)
- Tests looked in the wrong place for a control, plot data or text, while the repairs rewrote the module. *Still gets through:* The repair sees what the page really holds. It may still rewrite the module instead of the test. (`test_judged_by_code.test_a_failing_test_of_a_page_shows_once_what_the_page_holds`)
- The test itself was wrong, but it was left as it was and the repairs kept changing the code. *Still gets through:* The Tester is asked after two repairs that did not help. A test that is wrong and fails in changing ways is left to the Builder. (`test_judged_by_code.test_in_a_whole_build_they_are_asked_before_the_next_repair`)
- A test compared against a wrong expected number, so a correct module was repaired again and again. *Still gets through:* Cases without a formula, a wrong formula, and tests written in chat changes. (`test_meaningful_tests.test_code_works_the_number_out_and_the_builder_is_given_it`, `test_meaningful_tests.test_a_test_with_another_number_is_named`)
- A test demanded more than the method, grid or sample size can give. *Still gets through:* Limits that are computed, shared or missed tenfold; a special case in the calculation is not looked for. (`test_meaningful_tests.test_the_tester_corrects_the_limit_before_any_repair`, `test_meaningful_tests.test_a_guessed_limit_missed_by_a_little_is_found_and_corrected_in_its_place`)
- A test of a random result failed by chance although the method was correct. *Still gets through:* The failing test is tried with other seeds, and the repair is told the result. (`test_judged_by_code.test_a_failure_by_chance_is_told_from_a_fault`)
- A teammate's new tab made old tests fail, because they counted tabs or expected a certain last tab. *Still gets through:* Tests written earlier, tests expecting old default values, and modules that list their tabs by hand. (`test_meaningful_tests.test_every_way_to_speak_of_the_whole_module_fails_with_one_more_tab`, `test_meaningful_tests.test_the_builder_corrects_it_or_the_work_stands_with_a_note`)
- Tests of a part that was removed or changed on request were still required and kept failing. *Still gets through:* Tests that look for a removed control by its title are only discovered when they fail. (`test_static_pass.test_a_name_taken_away_that_another_file_still_uses`, `test_removed_parts.test_an_older_test_may_go_to_the_tester_and_this_requests_own_may_not`)
- A correction asked for by the user was delivered with no test that covers it. *Still gets through:* A test is asked for once when a change did more than looks. One that touches any test file counts as tested. (`test_judged_by_code.test_words_and_colours_need_no_test`)
- The question whether a criterion can be reached was never put to the developer, and repairs went on for nothing. *Still gets through:* One failing test that names neither its case nor a criterion still silences the question. (`test_criterion.test_a_test_named_after_a_case_belongs_to_that_cases_criteria`, `test_criterion.test_unreachable_threshold_asks_then_accept_finishes_the_build`)
- The first complete version of a module almost never passed its own tests. *Still gets through:* The first version still often needs a repair round. That is what the repairs are for. (`test_static_pass.test_only_the_file_is_asked_for_again_and_the_others_are_kept`, `test_meaningful_tests.test_the_tests_that_are_missing_are_asked_for_once_and_the_rest_is_kept`)

### The process, the team and their computers

- Good plans, designs and file lists were sent back for harmless matters of form, such as spelling of a name or label. *Still gets through:* A label outside the synonym list, or a too short text, still costs further answers before code mends the plan. (`test_build_ends.test_other_words_for_the_same_cost_no_second_answer`, `test_build_ends.test_names_of_tabs_and_results`)
- A run ended in an error, and the student could only retry or start over. *Still gets through:* It still ends as failed when no app or engine was written, nothing opens, or the model cannot be used. (`test_build_ends.test_an_answer_cut_off_every_time_leaves_what_came_through`, `test_build_ends.test_a_second_answer_that_is_no_file_set_does_not_lose_the_first`)
- An agent's answer was refused because it was empty or not in the required form, and was paid for again. *Still gets through:* Plain prose instead of the form is asked for again; an empty answer to a change request too, on purpose. (`test_build_ends.test_an_empty_answer_is_taken_and_the_manager_looks_where_it_says`, `test_build_ends.test_an_empty_repair_costs_one_answer_a_round`)
- The Builder replaced the platform's own style files, or put calculations into the page code instead of the engine. *Still gets through:* Calculations written into the page code are not seen. (`test_flow_checks.test_a_change_of_a_platform_file_alone_is_asked_for_in_the_modules_own_files`)
- The student asked to remove a button, and the finishing step put it back. *Still gets through:* The ruling is a model's; a wrong or unreadable one brings the button back without a word to the student. (`test_loose_ends.test_a_button_the_user_wanted_gone_is_not_put_back`, `test_loose_ends.test_a_change_request_that_drops_one_only_says_so`)
- The Builder knew that a part was missing, but nobody was told. *Still gets through:* A gap the Builder mentions only in its notes, and that code cannot see, is not picked up. (`test_loose_ends.test_what_the_builder_says_is_missing_is_finished_too`, `test_build_ends.test_with_a_failing_check_it_is_listed_too`)
- The agents said a change was done when nothing, or not all of it, had been done. *Still gets through:* The Project Manager compares the result with the request. When that fails twice, the summary says so. (`test_flow_checks.test_a_comparison_that_failed_is_made_again_and_its_absence_is_said`)
- Agents were asked again for work that was already done, or for repairs of tests that passed. *Still gets through:* If the Project Manager insists wrongly, work that is there is shown to the student as an open point. (`test_build_ends.test_an_empty_answer_is_taken_and_the_manager_looks_where_it_says`, `test_loose_ends.test_a_repair_that_writes_the_named_file_settles_it`)
- The same tab or the same plots were made twice, under two names or in place of a planned one. *Still gets through:* Asked about once, then an open point. The same plots in two planned tabs are not seen. (`test_flow_checks.test_a_tab_the_plan_does_not_have_is_asked_about_once`)
- Modules made earlier still have the old start script, old styles or a squeezed layout. *Still gets through:* A module nobody changes stays old, and its owner is not told. (`test_module_folders.test_the_start_script_does_not_build_the_app_to_see_whether_it_is_there`, `test_design_kit_versions.test_an_unedited_earlier_theme_is_replaced_and_no_model_is_asked`)
- The usage report showed less money than was really spent. *Still gets through:* Answers cut off at the length limit count for the budget but are missing in the report. (`test_build.test_calls_of_a_rejected_step_count_in_the_usage_report`, `test_clone_anywhere.test_copies_of_the_platform_on_the_same_data_keep_one_total`)
- Module previews went on running after the platform was closed, some for a week. *Still gets through:* After a crash or a forced kill they go on running, and the next start does not look for them. (`test_preview_signals.test_previews_stop_with_the_platform`)

## Not stopped: look for these yourself

Code cannot judge them well enough yet, or a check would blame too much good work.

### Science and what the plots show

- Fitting the rates of a differential equation did not recover the true rates, although a much better fit was possible.
- Correlated inputs share their feature importance, but the tab did not say so.
- The first model scored poorly because an important group of columns, the catalyst composition, was left out of its inputs.
- A plot named after the ensemble drew the single fit instead.
- The text on the page contradicted the plot, such as 'stalls' while the loss falls to zero.
- The grey 'no data' shading covered the measured range instead of the areas outside it.
- After switching to feet and miles, some numbers were converted and others stayed metric.
- After a request for a dark theme the tables stayed white with pale text, and a section became an empty dark block.
- The correlation heatmap had no colour bar, so its colours could not be read as values.
- The Predict tab showed only sliders and one number: no plot, no choice of catalyst, and inputs that could be computed.
- After an error the old curve stayed on the plot as if it were the answer.
- An example label from the agents' guidance appeared in the user's module.
- The Designer repeated old remarks about new pictures instead of looking at them.
- One fit in 200 ran away to a value of a million, and the average of all of them was shown as the result.
- After another data set was chosen, some plots followed and others kept the old result: an agent walked its old path through a new maze.
- The first random sample a tab opened with showed the opposite of the lesson: the worse method came out better.
- The page said that a table starts at -1 although a repair had changed it to 0.
- A click chose the neighbouring cell of a grid, because the place was cut off and not rounded.
- A plot beside the question already showed the answer the learner was asked to guess.
- A threshold had a slider in each of four tabs, and they did not follow each other.
- Messages used names from the code, such as debt_ratio.
- On a logarithmic axis no number was written between 1 and 10, so nobody could read a value there.

### Code, tests and speed

- Choosing another run changed nothing: the old curve stayed, and the plot did not name its run.
- Sliders could contradict each other: a total, its parts and their ratio were set independently.
- Two sliders started at their maximum value.
- A process that unfolds in time could only be seen still, not played.
- A test set a value no user could ever set, or a read-only one, so it failed or proved nothing.
- A test expected a result without ever pressing the button that makes it, so it always failed.
- Two runs of the same forest differed in the last digit, so an exact comparison failed.
- Tests failed on text columns and on the names of repeated columns in a table.

### The process, the team and their computers

- The Builder said a change was done but added that nothing had been run or confirmed.

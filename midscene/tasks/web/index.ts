/**
 * Web 端任务注册表：任务名 -> 巡检任务（与 App 的 tasks/app/index.ts 同构）。
 * 目录按 端/一级菜单/模块 三层组织，在此按板块分组注册。
 */
import type { SurveyTask } from '../../core/web/survey_runner.ts';

// 示例：
// import { exampleClickSurvey } from './primary/example/click_survey.ts';

export const webTasks: Record<string, SurveyTask> = {
  // 'example.click_survey': exampleClickSurvey,
};

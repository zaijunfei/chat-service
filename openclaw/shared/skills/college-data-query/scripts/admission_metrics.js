#!/usr/bin/env node
const https = require('https');
const http = require('http');
const url = require('url');
const { parseArgs } = require('util');

const API_BASE_URL = `${loadApiHost()}/api/zhizhou_pro/kaoyan_situation/admission_metrics`;

const parsedBaseUrl = new url.URL(API_BASE_URL);
const httpModule = parsedBaseUrl.protocol === 'https:' ? https : http;

function loadApiHost() {
  const apiHost = process.env.COLLEGE_DATA_API_HOST?.trim();
  if (!apiHost) {
    throw {
      error: "缺少必填环境变量 COLLEGE_DATA_API_HOST",
      code: -5,
    };
  }
  return apiHost
}

function queryAdmissionMetrics(params) {
  return new Promise((resolve, reject) => {
    const searchParams = new url.URLSearchParams(params);
    const requestUrl = `${API_BASE_URL}?${searchParams.toString()}`;

    httpModule.get(requestUrl, (resp) => {
      let data = '';
      resp.on('data', (chunk) => { data += chunk; });
      resp.on('end', () => {
        try {
          resolve(JSON.parse(data));
        } catch (e) {
          reject({ error: `响应解析失败: ${e.message}`, code: -2 });
        }
      });
    }).on('error', (e) => {
      reject({ error: `请求失败: ${e.message}`, code: -1 });
    }).setTimeout(10000, () => {
      reject({ error: '请求超时', code: -3 });
    });
  });
}

function normalizeArgs(argv) {
  const args = argv.slice(2);
  let collegeValue;
  const normalized = [];

  for (let i = 0; i < args.length; i++) {
    const arg = args[i];
    if (arg === '--college') {
      collegeValue = args[i + 1];
      i++;
      continue;
    }
    if (arg.startsWith('--college=')) {
      collegeValue = arg.slice('--college='.length);
      continue;
    }
    normalized.push(arg);
  }

  const hasSchool = normalized.some((a) => a === '--school' || a.startsWith('--school='));
  if (!hasSchool && collegeValue !== undefined) {
    normalized.push('--school', collegeValue);
  }

  return normalized;
}

async function main() {
  const { values } = parseArgs({
    args: normalizeArgs(process.argv),
    options: {
      school: { type: 'string' },
      major: { type: 'string' },
      year: { type: 'string' },
      limit: { type: 'string' }
    },
    strict: false,
  });

  // 校验必填参数
  if (!values.school || !values.major) {
    console.log(JSON.stringify({ error: '缺少必填参数：--school（院校名称）和--major（专业名称）都必须提供', code: -4 }));
    process.exit(1);
  }

  const params = {
    school_name: values.school,
    major_name: values.major
  };

  if (values.year) params.year = values.year;
  if (values.limit) params.limit = values.limit;

  try {
    const result = await queryAdmissionMetrics(params);
    console.log(JSON.stringify(result));
  } catch (err) {
    console.log(JSON.stringify(err));
  }
}

main();

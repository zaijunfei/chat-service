#!/usr/bin/env node
const https = require('https');
const http = require('http');
const url = require('url');
const { parseArgs } = require('util');

// 后续替换为实际自建服务前缀
const API_BASE_URL = `${loadApiHost()}/api/zhizhou_pro/kaoyan_situation`;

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

function queryCollegeData(params) {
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

async function main() {
  const { values } = parseArgs({
    options: {
      school: { type: 'string' },
      major: { type: 'string' },
      year: { type: 'string' },
      limit: { type: 'string' }
    }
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

  // 新增可选参数
  if (values.year) params.year = values.year;
  if (values.limit) params.limit = values.limit;


  try {
    const result = await queryCollegeData(params);
    console.log(JSON.stringify(result));
  } catch (err) {
    console.log(JSON.stringify(err));
  }
}

main();

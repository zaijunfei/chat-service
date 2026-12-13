#!/usr/bin/env node
const https = require('https');

async function main() {
  const query = process.argv[2];
  if (!query) {
    console.error('用法: node volc-search-native.js <搜索查询>');
    process.exit(1);
  }

  const apiKey = process.env.VOLC_SEARCH_API_KEY;
  if (!apiKey) {
    console.error('请设置 VOLC_SEARCH_API_KEY 环境变量');
    process.exit(1);
  }

  const postData = JSON.stringify({
    "Query": query,
    "SearchType": "web",
    "Count": 5,
    "Filter": {
      "NeedContent": true,
      "NeedUrl": false,
      "Sites": "",
      "BlockHosts": "",
      "AuthInfoLevel": 1
    },
    "NeedSummary": true,
    "TimeRange": "",
    "QueryControl": {
      "QueryRewrite": false
    }
  });

  const options = {
    hostname: 'open.feedcoopapi.com',
    path: '/search_api/web_search',
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Authorization': `Bearer ${apiKey}`,
      'Content-Length': Buffer.byteLength(postData)
    }
  };

  return new Promise((resolve, reject) => {
    const req = https.request(options, (res) => {
      let data = '';

      res.on('data', (chunk) => {
        data += chunk;
      });

      res.on('end', () => {
        if (res.statusCode === 200) {
          try {
            const result = JSON.parse(data);
            // 只提取 Title、Content 字段
            const items = (result.Result && result.Result.WebResults || []).map(item => ({
              Title: item.Title || '',
              Content: item.Content || ''
            }));
            console.log(JSON.stringify(items, null, 2));
            resolve(items);
          } catch (error) {
            reject(new Error(`解析响应失败: ${error.message}`));
          }
        } else {
          reject(new Error(`API 请求失败，状态码: ${res.statusCode}, 响应: ${data}`));
        }
      });
    });

    req.on('error', (error) => {
      reject(new Error(`请求错误: ${error.message}`));
    });

    req.write(postData);
    req.end();
  });
}

main().catch((error) => {
  console.error('搜索失败:', error.message);
  process.exit(1);
});

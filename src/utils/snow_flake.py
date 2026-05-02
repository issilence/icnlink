import time
import threading
import random

class Snowflake:
    def __init__(self):
        # 定义字符集：26个小写字母 + 10个数字
        self.characters = '0123456789abcdefghijklmnopqrstuvwxyz'
        self.base = len(self.characters)  # 36进制

        # 单工作节点优化：8位ID的分配调整
        # 将原来给工作节点的位分配给时间戳和序列号
        self.timestamp_bits = 15  # 增加到15位二进制，约等于5位36进制
        self.sequence_bits = 9    # 增加到9位二进制，约等于3位36进制

        # 最大值计算
        self.max_sequence = (1 << self.sequence_bits) - 1

        # 位移偏移量
        self.sequence_shift = 0
        self.timestamp_shift = self.sequence_bits

        # 起始时间戳（2023-01-01 00:00:00）
        self.twepoch = 1672531200000

        self.sequence = 0
        self.last_timestamp = -1
        self.lock = threading.Lock()
        # 增加随机种子，提高唯一性
        self.random_seed = random.randint(0, 0xFFFF)

    def _time_gen(self):
        return int(time.time() * 1000) - self.twepoch

    def _to_base36(self, number):
        """将整数转换为36进制字符串"""
        if number == 0:
            return self.characters[0]

        result = []
        while number > 0:
            result.append(self.characters[number % self.base])
            number = number // self.base

        return ''.join(reversed(result))

    def generate(self):
        with self.lock:
            timestamp = self._time_gen()

            # 增强的时间回拨处理
            if timestamp < self.last_timestamp:
                # 时间回拨较大时，使用随机种子和当前时间的组合
                current_real_time = int(time.time() * 1000)
                # 使用回拨时间、当前真实时间和随机种子的组合生成唯一值
                snowflake_id = ((current_real_time & ((1 << 10) - 1)) << (self.timestamp_shift + 6)) | \
                               ((self.random_seed & 0x3F) << self.timestamp_shift) | \
                               (self.sequence & ((1 << self.timestamp_shift) - 1))
                self.sequence = (self.sequence + 1) & self.max_sequence
                # 更新随机种子避免长期重复
                self.random_seed = (self.random_seed + random.randint(1, 100)) & 0xFFFF
            else:
                # 同一时间戳内序列号递增
                if timestamp == self.last_timestamp:
                    self.sequence = (self.sequence + 1) & self.max_sequence
                    # 序列号用完，等待下一毫秒
                    if self.sequence == 0:
                        timestamp = self._til_next_millis(self.last_timestamp)
                else:
                    self.sequence = 0

                self.last_timestamp = timestamp

                # 组合ID的各个部分（无需工作节点ID）
                snowflake_id = ((timestamp & ((1 << self.timestamp_bits) - 1)) << self.timestamp_shift) | \
                               (self.sequence & ((1 << self.sequence_bits) - 1))

            # 转换为36进制并确保8位长度
            base36_str = self._to_base36(snowflake_id).lower()
            # 不足8位前面补0
            return base36_str.zfill(8)

    def _til_next_millis(self, last_timestamp):
        timestamp = self._time_gen()
        while timestamp <= last_timestamp:
            # 短暂休眠避免CPU占用过高
            time.sleep(0.0001)
            timestamp = self._time_gen()
        return timestamp


# 使用示例
# if __name__ == "__main__":
#     generator = Snowflake()
#     print(generator.generate())
#     ids = set()
#
#     # 测试唯一性
#     for i in range(10000):
#         new_id = generator.generate()
#         assert len(new_id) == 8, f"ID长度不是8位: {new_id}"
#         assert new_id not in ids, f"ID重复: {new_id}"
#         assert all(c in '0123456789abcdefghijklmnopqrstuvwxyz' for c in new_id), f"ID包含非法字符: {new_id}"
#         ids.add(new_id)
#
#     print("测试通过！生成了10000个唯一的8位ID，包含小写字母和数字。")
#     print("示例ID:")
#     # 打印一些示例ID
#     for i, id_value in enumerate(list(ids)[:10]):
#         print(f"{i+1}: {id_value}")
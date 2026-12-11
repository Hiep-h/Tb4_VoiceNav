from glob import glob

from setuptools import setup

package_name = 'mission_manager'

setup(
    name=package_name,
    version='0.1.0',
    packages=[package_name],
    package_data={package_name: ['static/*']},
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/launch', glob('launch/*.launch.py')),
        ('share/' + package_name + '/static', glob('mission_manager/static/*')),
    ],
    install_requires=['setuptools'],
    zip_safe=False,
    maintainer='Hiep-h',
    maintainer_email='hiepga05102005@gmail.com',
    description='Mission Manager for the TB4 delivery robot: orders, permissions, web page.',
    license='Apache-2.0',
    entry_points={
        'console_scripts': [
            'mission_manager = mission_manager.mission_manager_node:main',
            'mission_users = mission_manager.mission_users:main',
            'hri_report = mission_manager.hri_report:main',
        ],
    },
)
